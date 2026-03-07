import os

class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY') or 'gym_secret_key_123'
    # Default to MySQL for local, but use Supabase for production
    # In Vercel, set DATABASE_URL as an environment variable
    SQLALCHEMY_DATABASE_URI = os.environ.get('DATABASE_URL') or 'mysql+mysqlconnector://root:Nikesh%402006@localhost/gym_management'
    SQLALCHEMY_TRACK_MODIFICATIONS = False
