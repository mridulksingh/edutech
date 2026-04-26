from src.database.session import engine, SessionLocal
db =  SessionLocal()
db.close()