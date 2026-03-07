import os

class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY') or 'gym_secret_key_123'
    
    # Handle Vercel/Supabase postgres:// vs postgresql:// requirement
    uri = os.environ.get('DATABASE_URL')
    if uri and uri.startswith("postgres://"):
        uri = uri.replace("postgres://", "postgresql://", 1)
        
    SQLALCHEMY_DATABASE_URI = uri or 'mysql+mysqlconnector://root:Nikesh%402006@localhost/gym_management'
    SQLALCHEMY_TRACK_MODIFICATIONS = False
