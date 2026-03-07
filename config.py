import os

class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY') or 'gym_secret_key_123'
    
    # 1. Grab whatever URI Vercel has set
    raw_uri = os.environ.get('DATABASE_URL') or os.environ.get('STORAGE_URL')
    
    if raw_uri:
        # 2. Force it to be postgresql:// (required by SQLAlchemy)
        if raw_uri.startswith("postgres://"):
            raw_uri = raw_uri.replace("postgres://", "postgresql://", 1)
            
        # 3. Clean up the URL to prevent "invalid parameter" errors
        # Split off any existing query parameters
        base_uri = raw_uri.split('?')[0]
        
        # 4. Force ONLY sslmode=require (fixes connection drops on Vercel)
        SQLALCHEMY_DATABASE_URI = f"{base_uri}?sslmode=require"
    else:
        # Fallback for local development
        SQLALCHEMY_DATABASE_URI = 'mysql+mysqlconnector://root:Nikesh%402006@localhost/gym_management'
        
    SQLALCHEMY_TRACK_MODIFICATIONS = False

