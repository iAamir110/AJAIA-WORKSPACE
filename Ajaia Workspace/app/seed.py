import os

from dotenv import load_dotenv
from sqlalchemy import select

from app.database import Base, SessionLocal, engine
from app.models import User
from app.security import hash_password


def seed_demo_users() -> None:
    """Idempotently seed demo user accounts from environment variables."""
    load_dotenv()
    Base.metadata.create_all(bind=engine)

    demo_accounts = [
        ("Aamir", "aamir@example.com", os.getenv("DEMO_AAMIR_PASSWORD")),
        ("Ali", "ali@example.com", os.getenv("DEMO_ALI_PASSWORD")),
    ]

    db = SessionLocal()
    try:
        for name, email, password in demo_accounts:
            if not password:
                raise RuntimeError(
                    f"Missing environment password for {email}. "
                    "Set DEMO_AAMIR_PASSWORD and DEMO_ALI_PASSWORD in .env."
                )

            existing = db.scalar(select(User).where(User.email == email))
            if existing is None:
                db.add(
                    User(
                        name=name,
                        email=email,
                        password_hash=hash_password(password),
                    )
                )
        db.commit()
    finally:
        db.close()


if __name__ == "__main__":
    seed_demo_users()
    print("Demo users seeded successfully.")
