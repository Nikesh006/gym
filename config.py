import os

class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY') or 'gym_secret_key_123'
    
    # Using SQLite for easy deployment on PythonAnywhere
    # This creates a file named 'gym.db' in your project folder
    basedir = os.path.abspath(os.path.dirname(__file__))
    SQLALCHEMY_DATABASE_URI = 'sqlite:///' + os.path.join(basedir, 'gym.db')
    
    SQLALCHEMY_TRACK_MODIFICATIONS = False
