import os

class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY') or 'gym_secret_key_123'
    
    # Try all common names Vercel might use based on your screenshot
    uri = os.environ.get('DATABASE_URL') or \
          os.environ.get('STORAGE_URL') or \
          os.environ.get('POSTGRES_URL') or \
          os.environ.get('SUPABASE_URL')

    if uri:
        # 1. Convert postgres:// to postgresql://
        if uri.startswith("postgres://"):
            uri = uri.replace("postgres://", "postgresql://", 1)
        
        # 2. Ensure sslmode=require is present for Supabase
        if "supabase.com" in uri and "sslmode=" not in uri:
            separator = "&" if "?" in uri else "?"
            uri += f"{separator}sslmode=require"
        
    SQLALCHEMY_DATABASE_URI = uri or 'mysql+mysqlconnector://root:Nikesh%402006@localhost/gym_management'
    SQLALCHEMY_TRACK_MODIFICATIONS = False
