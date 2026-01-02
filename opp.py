# opp.py

import asyncio
import csv
import aiohttp
from datetime import datetime, timedelta

from fastapi import FastAPI, Request, Depends
from fastapi.responses import RedirectResponse, HTMLResponse
from fastapi.templating import Jinja2Templates

from sqlalchemy import create_engine, Column, Integer, String, Float, DateTime
from sqlalchemy.orm import sessionmaker, declarative_base, Session

# Data model describes the structure of the tables in the database
Base = declarative_base()


class City(Base):
    __tablename__ = "cities"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True)
    latitude = Column(Float)
    longitude = Column(Float)
    temperature = Column(Float, default=0.0)
    last_updated = Column(DateTime)  # 初始为空


class DefaultCity(Base):
    __tablename__ = "default_cities"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True)
    latitude = Column(Float)
    longitude = Column(Float)


# Setting up database connection (SQLite) and creating tables on startup
DATABASE_URL = "sqlite:///./cities.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)

# FastAPI application initialization and Jinja2 templates setup
app = FastAPI()
templates = Jinja2Templates(directory="templates")


# Dependency for safely handling a database session in each request
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Helper asynchronous function to fetch weather from an external API
async def fetch_weather(session: aiohttp.ClientSession, latitude: float, longitude: float):
    url = f"https://api.open-meteo.com/v1/forecast?latitude={latitude}&longitude={longitude}&current_weather=true"
    try:
        async with session.get(url) as response:
            if response.status == 200:
                data = await response.json()
                return data['current_weather']['temperature']
    except Exception:
        return None


# Populate the default_cities table with data from CSV on the first app startup
@app.on_event("startup")
def on_startup():
    db = SessionLocal()
    try:
        if not db.query(DefaultCity).first():
            print("Populating default_cities table...")
            with open("cities.csv", "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    db.add(DefaultCity(
                        name=row["city"],
                        latitude=float(row["latitude"]),
                        longitude=float(row["longitude"])
                    ))
            db.commit()

        if not db.query(City).first():
            print("Populating empty cities table...")
            default_cities = db.query(DefaultCity).all()
            for dc in default_cities:
                db.add(City(name=dc.name, latitude=dc.latitude, longitude=dc.longitude))
            db.commit()
    finally:
        db.close()


# Displays the main page: reads the list of cities from the DB and renders the HTML template
@app.get("/")
async def read_root(request: Request, db: Session = Depends(get_db)):
    cities = db.query(City).order_by(City.temperature.desc()).all()
    return templates.TemplateResponse("index.html", {"request": request, "cities": cities})


# Removes a city by ID and redirects back to the main page
@app.post("/cities/remove/{city_id}")
async def remove_city(city_id: int, db: Session = Depends(get_db)):
    city_to_remove = db.query(City).filter(City.id == city_id).first()
    if city_to_remove:
        db.delete(city_to_remove)
        db.commit()
    return RedirectResponse("/", status_code=303)


# Resets the current list of cities and restores it from the default_cities table
@app.post("/cities/reset")
async def reset_cities(db: Session = Depends(get_db)):
    db.query(City).delete()
    default_cities = db.query(DefaultCity).all()
    for dc in default_cities:
        db.add(City(name=dc.name, latitude=dc.latitude, longitude=dc.longitude))
    db.commit()
    return RedirectResponse("/cities/update", status_code=303)


# Updates weather for all cities by making asynchronous requests to the external API
@app.post("/cities/update")
async def update_weather(db: Session = Depends(get_db)):
    cities_to_update = [
        city for city in db.query(City).all()
        if not city.last_updated or datetime.utcnow() - city.last_updated > timedelta(minutes=15)
    ]

    async with aiohttp.ClientSession() as session:
        tasks = []
        for city in cities_to_update:
            tasks.append(fetch_weather(session, city.latitude, city.longitude))

        temperatures = await asyncio.gather(*tasks)

        for city, temp in zip(cities_to_update, temperatures):
            if temp is not None:
                city.temperature = temp
                city.last_updated = datetime.utcnow()

    db.commit()
    return RedirectResponse("/", status_code=303)

