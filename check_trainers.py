from app import app
from models import Trainer

with app.app_context():
    trainers = Trainer.query.all()
    print(f"Total trainers: {len(trainers)}")
    for t in trainers:
        print(f"Trainer: {t.full_name}, Approved: {t.is_approved}")
