import os
import io
import random
import string
from datetime import datetime, timedelta, timezone

# Define IST offset
IST = timezone(timedelta(hours=5, minutes=30))

def get_ist_time():
    return datetime.now(IST).replace(tzinfo=None)
from werkzeug.utils import secure_filename
from flask import Flask, render_template, request, redirect, url_for, flash, send_file
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

# Register a font that supports Unicode INR symbol (₹)
# On Vercel (Linux), Windows paths will fail. 
# We'll default to Helvetica and only try to load Arial if it's available in a common Linux path or local folder.
USE_FONT = 'Helvetica'
try:
    # Potential Linux font paths or a local copy if you add one to your repo
    linux_font_path = '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'
    if os.path.exists(linux_font_path):
        pdfmetrics.registerFont(TTFont('Arial', linux_font_path))
        USE_FONT = 'Arial'
    elif os.path.exists('C:\\Windows\\Fonts\\arial.ttf'):
        pdfmetrics.registerFont(TTFont('Arial', 'C:\\Windows\\Fonts\\arial.ttf'))
        USE_FONT = 'Arial'
except Exception as e:
    pass

from sqlalchemy import text
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from flask_bcrypt import Bcrypt
from config import Config
from models import db, User, Member, Trainer, WorkoutPlan, Payment, MembershipPlan, Attendance, Equipment, EquipmentUsage, WeightLog, Booking, Amenity, CustomPlan, ExportLog
import json
from functools import wraps

app = Flask(__name__)
app.config.from_object(Config)

# These must be set BEFORE db.init_app
app.config['UPLOAD_FOLDER'] = 'static/uploads'
app.config['ALLOWED_EXTENSIONS'] = {'png', 'jpg', 'jpeg', 'gif'}

db.init_app(app)
bcrypt = Bcrypt(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'

def allowed_file(filename):
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in app.config['ALLOWED_EXTENSIONS']

# Initialize DB tables if they don't exist (only locally, or if needed)
# On Vercel, we prefer to have migrated already.
with app.app_context():
    try:
        # Force table creation on boot to prevent "relation does not exist" 500 errors
        db.create_all()
    except Exception as e:
        print(f"Error creating tables: {e}")

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

def role_required(roles):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not current_user.is_authenticated or current_user.role not in roles:
                flash('ACCESS DENIED: YOU DO NOT HAVE THE REQUIRED AUTHORIZATION LEVEL.', 'danger')
                return redirect(url_for('login'))
            return f(*args, **kwargs)
        return decorated_function
    return decorator

# New decorator for shift requirement
def trainer_shift_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # Only enforce for trainers, admins have full power always
        if current_user.is_authenticated and current_user.role == 'trainer':
            trainer = Trainer.query.filter_by(user_id=current_user.id).first()
            if trainer:
                # Check for active shift today
                active_shift = Attendance.query.filter_by(trainer_id=trainer.id, date=get_ist_time().date(), check_out=None).first()
                if not active_shift:
                    flash('SHIFT PROTOCOL: YOU MUST CHECK-IN FOR YOUR SHIFT TO ACCESS COMPLETE GYM DATA.', 'warning')
                    return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated_function

@app.route('/')
def home():
    return redirect(url_for('login'))

@app.route('/health')
def health():
    try:
        # Check database connection
        db.session.execute(text('SELECT 1'))
        return {"status": "healthy", "database": "connected"}, 200
    except Exception as e:
        # IMPORTANT: This will show the real error on your screen
        return {"status": "error", "message": str(e), "db_uri": str(app.config['SQLALCHEMY_DATABASE_URI']).split('@')[1] if '@' in str(app.config['SQLALCHEMY_DATABASE_URI']) else "No URI"}, 500

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user = User.query.filter_by(username=username).first()
        
        if user and bcrypt.check_password_hash(user.password, password):
            if user.deletion_requested:
                flash('Your account is scheduled for deletion and is pending admin approval. Access restricted.', 'danger')
                return redirect(url_for('login'))
                
            if user.role == 'trainer':
                trainer = Trainer.query.filter_by(user_id=user.id).first()
                if trainer and not trainer.is_approved:
                    flash('Your  coach registration is pending admin approval. Access denied.', 'warning')
                    return redirect(url_for('login'))
            elif user.role == 'user':
                member = Member.query.filter_by(user_id=user.id).first()
                if member and not member.is_approved:
                    flash('Your athlete registration is pending admin approval. Access denied.', 'warning')
                    return redirect(url_for('login'))
            
            login_user(user)
            
            # Update login count and show appropriate message
            if user.login_count == 0:
                flash(f'Welcome to Nammude Gym, {user.username}!', 'success')
            else:
                flash(f'Welcome back, {user.username}!', 'success')
            
            user.login_count += 1
            db.session.commit()
            
            return redirect(url_for('dashboard'))
        else:
            flash('Login unsuccessful. Please check username and password.', 'danger')
            
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    
    if request.method == 'POST':
        username = request.form.get('username')
        email = request.form.get('email')
        phone = request.form.get('phone')
        password = request.form.get('password')
        role = request.form.get('role', 'user') # default is user
        
        # Profile Picture Handling
        profile_pic_filename = 'default.png'
        if 'profile_pic' in request.files:
            file = request.files['profile_pic']
            if file and file.filename != '' and allowed_file(file.filename):
                filename = secure_filename(file.filename)
                # Add username prefix to make it unique
                filename = f"{username}_{filename}"
                file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
                profile_pic_filename = filename

        user_exists = User.query.filter((User.username == username) | (User.email == email)).first()
        if user_exists:
            flash('Username or Email already exists.', 'danger')
            return redirect(url_for('register'))

        hashed_password = bcrypt.generate_password_hash(password).decode('utf-8')
        new_user = User(username=username, email=email, phone=phone, password=hashed_password, role=role, profile_pic=profile_pic_filename)
        db.session.add(new_user)
        db.session.commit()

        if role == 'user':
            workout_days = request.form.getlist('workout_days')
            workout_days_str = ", ".join(workout_days)
            
            # Safely handle numeric inputs
            height_raw = request.form.get('height')
            weight_raw = request.form.get('weight')
            height = float(height_raw) if height_raw and height_raw.strip() else None
            weight = float(weight_raw) if weight_raw and weight_raw.strip() else None
            
            plan_id_raw = request.form.get('plan_id')
            plan_id = int(plan_id_raw) if plan_id_raw and plan_id_raw.strip() else None
            
            member = Member(user_id=new_user.id, full_name=username, phone=phone, is_approved=False, 
                            workout_days=workout_days_str, height=height, weight=weight, plan_id=plan_id)
            db.session.add(member)
        elif role == 'trainer':
            experience = request.form.get('experience', 0)
            specialization = request.form.get('specialization', 'Strength Training')
            trainer = Trainer(user_id=new_user.id, full_name=username, specialization=specialization, experience=experience, phone=phone, is_approved=False)
            db.session.add(trainer)
        
        db.session.commit()
        flash('Account created successfully!', 'success')
        return redirect(url_for('login'))
        
    plans = MembershipPlan.query.all()
    return render_template('register.html', plans=plans)

@app.context_processor
def inject_now():
    active_session = None
    pending_bookings_count = 0
    if current_user.is_authenticated:
        if current_user.role == 'trainer':
            trainer = Trainer.query.filter_by(user_id=current_user.id).first()
            if trainer:
                active_session = Attendance.query.filter_by(trainer_id=trainer.id, date=get_ist_time().date(), check_out=None).first()
                pending_bookings_count = Booking.query.filter_by(trainer_id=trainer.id, status='Pending').count()
        elif current_user.role == 'admin':
            pending_bookings_count = Booking.query.filter_by(status='Pending').count()
            
    return {'now': get_ist_time(), 'active_session': active_session, 'pending_bookings_count': pending_bookings_count}

@app.route('/dashboard')
@login_required
def dashboard():
    if current_user.role == 'admin':
        members_count = Member.query.filter_by(is_approved=True).count()
        pending_members_count = Member.query.filter_by(is_approved=False).count()
        trainers_count = Trainer.query.filter_by(is_approved=True).count()
        pending_trainers_count = Trainer.query.filter_by(is_approved=False).count()
        deletion_requests_count = User.query.filter_by(deletion_requested=True).count()
        # Calculate daily gross revenue (TODAY only)
        today = get_ist_time().date()
        total_revenue = db.session.query(db.func.sum(Payment.amount)).filter(db.func.date(Payment.payment_date) == today).scalar()
        if total_revenue is None:
            total_revenue = 0
            
        # Get activity logs for TODAY only (IST)
        today = get_ist_time().date()
        recent_check_ins = Attendance.query.filter_by(date=today).order_by(Attendance.check_in.desc()).all()
        recent_payments = Payment.query.filter(db.func.date(Payment.payment_date) == today).order_by(Payment.payment_date.desc()).all()
        
        recent_logs = []
        for a in recent_check_ins:
            user_name = 'Unknown'
            if a.member:
                user_name = a.member.full_name
            elif a.trainer:
                user_name = f"{a.trainer.full_name} (Coach)"
            
            recent_logs.append({
                'type': 'Attendance', 
                'user': user_name, 
                'time': a.check_in, 
                'out_time': a.check_out,
                'msg': 'Check-in session'
            })
        for p in recent_payments:
            recent_logs.append({
                'type': 'Payment', 
                'user': p.member.full_name if p.member else 'Unknown', 
                'time': p.payment_date, 
                'out_time': None,
                'msg': f'Paid ₹{p.amount}'
            })
        
        recent_logs.sort(key=lambda x: x['time'], reverse=True)
        # We can still limit it to the most recent 10 of today if desired
        recent_logs = recent_logs[:10]

        return render_template('admin_dashboard.html', 
                               members_count=members_count, 
                               pending_members_count=pending_members_count,
                               trainers_count=trainers_count, 
                               pending_trainers_count=pending_trainers_count, 
                               deletion_requests_count=deletion_requests_count,
                               total_revenue=total_revenue,
                               recent_logs=recent_logs)
    elif current_user.role == 'trainer':
        trainer = Trainer.query.filter_by(user_id=current_user.id).first()
        active_session = Attendance.query.filter_by(trainer_id=trainer.id, date=get_ist_time().date(), check_out=None).first() if trainer else None
        admins = User.query.filter_by(role='admin').all()
        members = Member.query.all()
        # Fetch today's records for the session count metric
        records = Attendance.query.filter_by(date=get_ist_time().date()).all()
        return render_template('trainer_dashboard.html', 
                               trainer=trainer, 
                               admins=admins, 
                               members=members, 
                               active_session=active_session,
                               records=records)
    else:
        member = Member.query.filter_by(user_id=current_user.id).first()
        
        # Check if membership has expired
        if member and member.expiry_date and member.expiry_date < get_ist_time():
            member.status = 'Expired'
            db.session.commit()
            
        # Calculate actual sessions logged
        sessions_count = Attendance.query.filter_by(member_id=member.id).count() if member else 0
        
        # Get latest workout protocol
        latest_workout = WorkoutPlan.query.filter_by(member_id=member.id).order_by(WorkoutPlan.created_at.desc()).first() if member else None
        
        admins = User.query.filter_by(role='admin').all()
        trainers = Trainer.query.filter_by(is_approved=True).all()
        return render_template('user_dashboard.html', 
                               member=member, 
                               admins=admins, 
                               trainers=trainers, 
                               sessions_count=sessions_count,
                               latest_workout=latest_workout)

@app.route('/book_session', methods=['GET', 'POST'])
@login_required
@role_required(['user', 'admin'])
def book_session():
    if request.method == 'POST':
        trainer_id = request.form.get('trainer_id')
        equipment_id = request.form.get('equipment_id')
        booking_date_str = request.form.get('booking_date')
        booking_time_from_str = request.form.get('booking_time_from')
        booking_time_to_str = request.form.get('booking_time_to')
        
        # PROTOCOL CHECK: Mandatory Date and Time Range
        if not booking_date_str or not booking_time_from_str or not booking_time_to_str:
            flash('PROTOCOL ERROR: TARGET DATE, FROM TIME, AND TO TIME ARE COMPULSORY FOR ALL SESSIONS.', 'danger')
            return redirect(url_for('book_session'))
        
        # Admin can select member, User books for themselves
        if current_user.role == 'admin':
            member_id = request.form.get('member_id')
        else:
            member = Member.query.filter_by(user_id=current_user.id).first()
            member_id = member.id if member else None
            
        if not member_id:
            flash('Error: No valid athlete profile found for booking.', 'danger')
            return redirect(url_for('dashboard'))
        
        try:
            booking_date = datetime.strptime(booking_date_str, '%Y-%m-%d').date()
            booking_time_from = datetime.strptime(booking_time_from_str, '%H:%M').time()
            booking_time_to = datetime.strptime(booking_time_to_str, '%H:%M').time()
            
            # Convert to integers for safety
            t_id = int(trainer_id) if trainer_id else None
            e_id = int(equipment_id) if (equipment_id and equipment_id.strip() != "") else None
            m_id = int(member_id) if member_id else None

            # Equipment Availability Check (Checking against BOTH Confirmed and Pending for safety)
            if e_id:
                equip = Equipment.query.get(e_id)
                if equip:
                    overlapping_count = Booking.query.filter(
                        Booking.equipment_id == e_id,
                        Booking.booking_date == booking_date,
                        Booking.status.in_(['Confirmed', 'Pending']),
                        Booking.booking_time_from < booking_time_to,
                        Booking.booking_time_to > booking_time_from
                    ).count()
                    
                    if overlapping_count >= equip.quantity:
                        flash(f'BOOKING ERROR: {equip.name.upper()} IS FULLY RESERVED FOR THIS TIME SLOT. PLEASE SELECT ANOTHER GEAR OR WINDOW.', 'danger')
                        return redirect(url_for('book_session'))

            # Admins automatically confirm the booking
            status = 'Confirmed' if current_user.role == 'admin' else 'Pending'
            
            new_booking = Booking(
                member_id=m_id, 
                trainer_id=t_id, 
                equipment_id=e_id,
                booking_date=booking_date, 
                booking_time_from=booking_time_from, 
                booking_time_to=booking_time_to,
                status=status,
                created_by_role=current_user.role
            )
            db.session.add(new_booking)
            db.session.commit()
            
            if current_user.role == 'admin':
                flash('Training session and equipment have been successfully booked.', 'success')
                return redirect(url_for('my_bookings'))
            else:
                flash('Your session has been booked. Equipment availability will be locked upon coach confirmation.', 'success')
                return redirect(url_for('dashboard'))
        except Exception as e:
            db.session.rollback()
            import traceback
            traceback.print_exc() # This will show the real error in your terminal
            flash(f'ERROR: Session archive failed. {e}', 'danger')
            return redirect(url_for('book_session'))
            
    trainers = Trainer.query.filter_by(is_approved=True).all()
    members = Member.query.filter_by(is_approved=True).all() if current_user.role == 'admin' else []
    
    # Calculate real-time availability for the booking form
    equipment_list = Equipment.query.filter_by(status='Working').all()
    now = get_ist_time()
    current_time = now.time()
    
    for gear in equipment_list:
        today_bookings = Booking.query.filter(
            Booking.equipment_id == gear.id,
            Booking.status.in_(['Confirmed', 'Pending']),
            Booking.booking_date == now.date()
        ).all()
        
        occupied = 0
        for b in today_bookings:
            if b.booking_time_from < b.booking_time_to:
                if b.booking_time_from <= current_time <= b.booking_time_to:
                    occupied += 1
            else:
                if current_time >= b.booking_time_from or current_time <= b.booking_time_to:
                    occupied += 1
                    
        gear.available_now = max(0, gear.quantity - occupied)
    
    return render_template('book_session.html', 
                           trainers=trainers, 
                           members=members, 
                           equipment=equipment_list)

@app.route('/api/check_equipment_availability')
@login_required
def check_equipment_availability():
    date_str = request.args.get('date')
    time_from_str = request.args.get('from')
    time_to_str = request.args.get('to')
    
    if not all([date_str, time_from_str, time_to_str]):
        return json.dumps({'error': 'Missing parameters'}), 400
        
    try:
        selected_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        time_from = datetime.strptime(time_from_str, '%H:%M').time()
        time_to = datetime.strptime(time_to_str, '%H:%M').time()
    except ValueError:
        return json.dumps({'error': 'Invalid format'}), 400
        
    all_gear = Equipment.query.filter_by(status='Working').all()
    availability = []
    
    for gear in all_gear:
        overlapping_count = Booking.query.filter(
            Booking.equipment_id == gear.id,
            Booking.booking_date == selected_date,
            Booking.status.in_(['Confirmed', 'Pending']),
            Booking.booking_time_from < time_to,
            Booking.booking_time_to > time_from
        ).count()
        
        available_count = max(0, gear.quantity - overlapping_count)
        availability.append({
            'id': gear.id,
            'name': gear.name.upper(),
            'available': available_count,
            'total': gear.quantity
        })
        
    return json.dumps(availability)

@app.route('/my_bookings')
@login_required
def my_bookings():
    selected_date_str = request.args.get('date')
    today = get_ist_time().date()
    
    query = Booking.query
    
    if selected_date_str:
        try:
            selected_date = datetime.strptime(selected_date_str, '%Y-%m-%d').date()
            query = query.filter(Booking.booking_date == selected_date)
        except ValueError:
            query = query.filter(Booking.booking_date >= today)
    else:
        # Default: Show only today and future bookings
        query = query.filter(Booking.booking_date >= today)

    if current_user.role == 'user':
        member = Member.query.filter_by(user_id=current_user.id).first()
        bookings = query.filter_by(member_id=member.id).order_by(Booking.booking_date.asc()).all() if member else []
    elif current_user.role == 'trainer':
        trainer = Trainer.query.filter_by(user_id=current_user.id).first()
        bookings = query.filter_by(trainer_id=trainer.id).order_by(Booking.booking_date.asc()).all() if trainer else []
    else:
        bookings = query.order_by(Booking.booking_date.asc()).all()
        
    return render_template('bookings.html', bookings=bookings, selected_date=selected_date_str)

@app.route('/update_booking_status/<int:booking_id>', methods=['POST'])
@login_required
@role_required(['trainer', 'admin'])
def update_booking_status(booking_id):
    booking = Booking.query.get_or_404(booking_id)
    status = request.form.get('status')
    if status in ['Confirmed', 'Cancelled']:
        booking.status = status
        db.session.commit()
        flash(f'Booking status updated to {status}.', 'success')
    return redirect(url_for('my_bookings'))

@app.route('/cancel_booking/<int:booking_id>', methods=['POST'])
@login_required
def cancel_booking(booking_id):
    booking = Booking.query.get_or_404(booking_id)
    
    # Check authorization: Only the member who booked it or an admin can cancel
    if current_user.role == 'user':
        member = Member.query.filter_by(user_id=current_user.id).first()
        if not member or booking.member_id != member.id:
            flash('Unauthorized: You can only cancel your own bookings.', 'danger')
            return redirect(url_for('my_bookings'))
    
    # Check if already cancelled
    if booking.status == 'Cancelled':
        flash('This booking is already cancelled.', 'info')
        return redirect(url_for('my_bookings'))

    booking.status = 'Cancelled'
    db.session.commit()
    flash('Your session has been cancelled. Reserved equipment is now back in stock for this slot.', 'warning')
    return redirect(url_for('my_bookings'))

@app.route('/update_weight', methods=['POST'])
@login_required
@role_required(['user'])
def update_weight():
    member = Member.query.filter_by(user_id=current_user.id).first()
    if member:
        new_weight = request.form.get('weight')
        if new_weight:
            weight_val = float(new_weight)
            member.weight = weight_val
            # Log it
            log = WeightLog(member_id=member.id, weight=weight_val)
            db.session.add(log)
            db.session.commit()
            flash('Your transformation progress has been logged.', 'success')
    return redirect(url_for('dashboard'))

@app.route('/progress')
@login_required
def view_progress():
    member = Member.query.filter_by(user_id=current_user.id).first()
    if not member:
        return redirect(url_for('dashboard'))
    
    weight_logs = WeightLog.query.filter_by(member_id=member.id).order_by(WeightLog.date.asc()).all()
    return render_template('progress.html', member=member, weight_logs=weight_logs)

@app.route('/logout')
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/build_custom_plan', methods=['GET', 'POST'])
@login_required
@role_required(['user'])
def build_custom_plan():
    member = Member.query.filter_by(user_id=current_user.id).first()
    if request.method == 'POST':
        selected_days = request.form.getlist('days')
        selected_amenities_ids = request.form.getlist('amenities')
        
        amenities = Amenity.query.filter(Amenity.id.in_(selected_amenities_ids)).all()
        amenity_names = [a.name for a in amenities]
        
        # Calculate price: (Sum of amenity daily prices + Base Gym Access 50rs) * number of days * 4 weeks
        base_daily_price = 50.0 
        daily_amenity_total = sum(a.price_per_day for a in amenities)
        
        total_daily = base_daily_price + daily_amenity_total
        num_days_per_week = len(selected_days)
        
        # Monthly estimate (4 weeks)
        total_price = total_daily * num_days_per_week * 4
        
        new_custom_plan = CustomPlan(
            member_id=member.id,
            selected_days=", ".join(selected_days),
            amenities=json.dumps(amenity_names),
            total_price=total_price,
            status='Pending'
        )
        db.session.add(new_custom_plan)
        db.session.commit()
        flash(f'Custom plan request submitted! Estimated Monthly Total: ₹{total_price:.2f}', 'success')
        return redirect(url_for('dashboard'))
        
    amenities = Amenity.query.all()
    days_of_week = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
    return render_template('build_custom_plan.html', amenities=amenities, days_of_week=days_of_week)

@app.route('/admin/custom_plans')
@login_required
@role_required(['admin'])
def manage_custom_plans():
    plans = CustomPlan.query.order_by(CustomPlan.created_at.desc()).all()
    return render_template('admin_custom_plans.html', plans=plans, json=json)

@app.route('/admin/approve_custom_plan/<int:plan_id>', methods=['POST'])
@login_required
@role_required(['admin'])
def approve_custom_plan(plan_id):
    plan = CustomPlan.query.get_or_404(plan_id)
    plan.status = 'Approved'
    
    # Record payment
    new_payment = Payment(member_id=plan.member_id, amount=plan.total_price, status='Paid')
    db.session.add(new_payment)
    
    # Update member status and expiry (30 days for custom plan)
    member = Member.query.get(plan.member_id)
    member.status = 'Active'
    member.expiry_date = get_ist_time() + timedelta(days=30)
    member.workout_days = plan.selected_days
    
    db.session.commit()
    flash(f'Custom plan for {member.full_name} approved and payment of ₹{plan.total_price} recorded.', 'success')
    return redirect(url_for('manage_custom_plans'))

@app.cli.command("init-db")
def init_db():
    db.create_all()
    
    # Manual schema update for existing tables
    try:
        # MembershipPlan updates
        try:
            db.session.execute(text("ALTER TABLE membership_plan ADD COLUMN duration_days INTEGER DEFAULT 30"))
            db.session.commit()
        except Exception:
            db.session.rollback()

        # Equipment updates
        try:
            db.session.execute(text("ALTER TABLE equipment ADD COLUMN quantity INTEGER DEFAULT 1"))
            db.session.commit()
        except Exception:
            db.session.rollback()

        # Booking updates - ADDED INDIVIDUALLY TO PREVENT SILENT FAILURES
        for col_def in [
            "ALTER TABLE booking ADD COLUMN booking_time_from TIME",
            "ALTER TABLE booking ADD COLUMN booking_time_to TIME",
            "ALTER TABLE booking ADD COLUMN equipment_id INTEGER REFERENCES equipment(id)",
            "ALTER TABLE booking ADD COLUMN created_by_role VARCHAR(20) DEFAULT 'user'"
        ]:
            try:
                db.session.execute(text(col_def))
                db.session.commit()
            except Exception:
                db.session.rollback()

    except Exception as e:
        print(f"Migration Notice: {e}")
    
    # Create an admin if not exists
    if not User.query.filter_by(username='admin').first():
        admin = User(username='admin', email='admin@gym.com', password='admin123', role='admin')
        db.session.add(admin)
        
    # Create default plans if not exists
    if not MembershipPlan.query.first():
        plans = [
            MembershipPlan(name='Monthly', price=1500, duration_days=30, features='Standard Gym Access, Locker Room'),
            MembershipPlan(name='Quarterly', price=4000, duration_days=90, features='Standard Gym Access, Locker Room, 2 Guest Passes'),
            MembershipPlan(name='Yearly', price=12000, duration_days=365, features='All Access, Personal Trainer Intro, Unlimited Guest Passes')
        ]
        db.session.add_all(plans)

    # Create default amenities if not exists
    if not Amenity.query.first():
        amenities = [
            Amenity(name='Elite Locker Access', price_per_day=10),
            Amenity(name='Steam & Sauna Protocol', price_per_day=25),
            Amenity(name='Personal Trainer Assistance', price_per_day=100),
            Amenity(name='Supplement Bar Credits', price_per_day=40),
            Amenity(name='VIP Shower Lounge', price_per_day=15)
        ]
        db.session.add_all(amenities)
    
    db.session.commit()
    print("Database initialized with updated schema, default plans and amenities!")

@app.route('/payments')
@login_required
@role_required(['admin', 'user'])
def view_payments():
    # Get selected date range from query params
    start_date_str = request.args.get('start_date')
    end_date_str = request.args.get('end_date')
    
    today = get_ist_time().date()
    
    # Default values for template display
    display_start = start_date_str or today.strftime('%Y-%m-%d')
    display_end = end_date_str or today.strftime('%Y-%m-%d')

    if current_user.role == 'admin':
        query = Payment.query
        if start_date_str and end_date_str:
            try:
                start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
                query = query.filter(db.func.date(Payment.payment_date) >= start_date, 
                                     db.func.date(Payment.payment_date) <= end_date)
            except ValueError:
                pass
        else:
            query = query.filter(db.func.date(Payment.payment_date) == today)
            
        payments = query.all()
    else:
        member = Member.query.filter_by(user_id=current_user.id).first()
        payments = Payment.query.filter_by(member_id=member.id).all() if member else []

    return render_template('payments.html', 
                           payments=payments, 
                           start_date=display_start, 
                           end_date=display_end)

@app.route('/add_payment', methods=['GET', 'POST'])
@login_required
@role_required(['admin'])
def add_payment():
    if request.method == 'POST':
        member_id = request.form.get('member_id')
        amount_raw = request.form.get('amount')
        amount = float(amount_raw) if amount_raw else 0
        new_payment = Payment(member_id=member_id, amount=amount)
        db.session.add(new_payment)
        
        # Update member expiry date
        member = Member.query.get(member_id)
        if member:
            # Set validity from today based on plan duration (default to 30 if not set)
            duration = member.plan.duration_days if member.plan else 30
            member.expiry_date = get_ist_time() + timedelta(days=duration)
            member.status = 'Active' 
            
        db.session.commit()
        flash(f'Payment recorded successfully! Membership valid for {duration} days.', 'success')
        return redirect(url_for('view_payments'))
    members = Member.query.filter_by(is_approved=True).all()
    return render_template('add_payment.html', members=members)

@app.route('/workouts')
@login_required
def view_workouts():
    if current_user.role == 'trainer':
        trainer = Trainer.query.filter_by(user_id=current_user.id).first()
        workouts = WorkoutPlan.query.filter_by(trainer_id=trainer.id).all() if trainer else []
    elif current_user.role == 'user':
        member = Member.query.filter_by(user_id=current_user.id).first()
        workouts = WorkoutPlan.query.filter_by(member_id=member.id).all() if member else []
    else:
        workouts = WorkoutPlan.query.all()
    return render_template('workouts.html', workouts=workouts)

@app.route('/assign_workout', methods=['GET', 'POST'])
@login_required
@role_required(['trainer', 'admin'])
@trainer_shift_required
def assign_workout():
    if request.method == 'POST':
        member_id = request.form.get('member_id')
        plan_name = request.form.get('plan_name')
        exercises = request.form.get('exercises')
        day = request.form.get('day')
        
        trainer = Trainer.query.filter_by(user_id=current_user.id).first()
        if trainer:
            trainer_id = trainer.id
        else:
            first_trainer = Trainer.query.first()
            if not first_trainer:
                flash('Error: No trainers exist in the system to assign this workout.', 'danger')
                return redirect(url_for('assign_workout'))
            trainer_id = first_trainer.id

        new_plan = WorkoutPlan(member_id=member_id, trainer_id=trainer_id, plan_name=plan_name, exercises=exercises, day=day)
        db.session.add(new_plan)
        db.session.commit()
        flash('Workout plan assigned!', 'success')
        return redirect(url_for('view_workouts'))
    members = Member.query.filter_by(is_approved=True).all()
    return render_template('assign_workout.html', members=members)

@app.route('/delete_workout/<int:workout_id>', methods=['POST'])
@login_required
@role_required(['trainer', 'admin'])
@trainer_shift_required
def delete_workout(workout_id):
    workout = WorkoutPlan.query.get_or_404(workout_id)
    db.session.delete(workout)
    db.session.commit()
    flash('Workout protocol deleted successfully.', 'success')
    return redirect(url_for('view_workouts'))

@app.route('/edit_trainer_profile', methods=['GET', 'POST'])
@login_required
@role_required(['trainer'])
@trainer_shift_required
def edit_trainer_profile():
    trainer = Trainer.query.filter_by(user_id=current_user.id).first()
    if request.method == 'POST':
        full_name = request.form.get('full_name')
        phone = request.form.get('phone')
        specialization = request.form.get('specialization')
        experience = request.form.get('experience')
        
        # Profile Picture Update
        if 'profile_pic' in request.files:
            file = request.files['profile_pic']
            if file and file.filename != '' and allowed_file(file.filename):
                filename = secure_filename(file.filename)
                filename = f"{current_user.username}_{filename}"
                file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
                current_user.profile_pic = filename

        # Update User data
        current_user.phone = phone
        
        # Update Trainer data
        if trainer:
            trainer.full_name = full_name
            trainer.phone = phone
            trainer.specialization = specialization
            trainer.experience = int(experience) if experience and experience.strip() else 0
        
        db.session.commit()
        flash('Your coach profile has been successfully evolved.', 'success')
        return redirect(url_for('dashboard'))
        
    return render_template('edit_trainer_profile.html', trainer=trainer)

@app.route('/edit_profile', methods=['GET', 'POST'])
@login_required
@role_required(['user'])
def edit_profile():
    member = Member.query.filter_by(user_id=current_user.id).first()
    if request.method == 'POST':
        full_name = request.form.get('full_name')
        phone = request.form.get('phone')
        height = request.form.get('height')
        weight = request.form.get('weight')
        workout_days = request.form.getlist('workout_days')
        
        # Profile Picture Update
        if 'profile_pic' in request.files:
            file = request.files['profile_pic']
            if file and file.filename != '' and allowed_file(file.filename):
                filename = secure_filename(file.filename)
                filename = f"{current_user.username}_{filename}"
                file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
                current_user.profile_pic = filename

        # Update User data
        current_user.phone = phone
        
        # Update Member data
        if member:
            member.full_name = full_name
            member.phone = phone
            member.height = float(height) if height and height.strip() else None
            member.weight = float(weight) if weight and weight.strip() else None
            member.workout_days = ", ".join(workout_days)
        
        db.session.commit()
        flash('Your profile has been successfully evolved.', 'success')
        return redirect(url_for('dashboard'))
        
    return render_template('edit_profile.html', member=member)

@app.route('/profile/<int:user_id>')
@login_required
def view_profile(user_id):
    user = User.query.get_or_404(user_id)
    
    # Check permissions: Admins/Trainers can see anyone, users can only see their own
    if current_user.role == 'user' and current_user.id != user_id:
        flash('Unauthorized access to private profile archive.', 'danger')
        return redirect(url_for('dashboard'))
    
    # Get associated profile data
    member = Member.query.filter_by(user_id=user_id).first()
    trainer = Trainer.query.filter_by(user_id=user_id).first()
    
    # Get associated workouts and payments
    workouts = []
    payments = []
    if member:
        workouts = WorkoutPlan.query.filter_by(member_id=member.id).all()
        payments = Payment.query.filter_by(member_id=member.id).all()
    elif trainer:
        workouts = WorkoutPlan.query.filter_by(trainer_id=trainer.id).all()

    return render_template('profile_view.html', user=user, member=member, trainer=trainer, workouts=workouts, payments=payments)

@app.route('/delete_member/<int:member_id>', methods=['POST'])
@login_required
@role_required(['admin'])
def delete_member(member_id):
    member = Member.query.get_or_404(member_id)
    user = User.query.get(member.user_id)
    
    # Delete related plans and payments first
    WorkoutPlan.query.filter_by(member_id=member.id).delete()
    Payment.query.filter_by(member_id=member.id).delete()
    
    db.session.delete(member)
    if user:
        db.session.delete(user)
    
    db.session.commit()
    
    # Reset auto-increment
    db.session.execute(db.text("ALTER TABLE user AUTO_INCREMENT = 1"))
    db.session.execute(db.text("ALTER TABLE member AUTO_INCREMENT = 1"))
    db.session.execute(db.text("ALTER TABLE workout_plan AUTO_INCREMENT = 1"))
    db.session.execute(db.text("ALTER TABLE payment AUTO_INCREMENT = 1"))
    db.session.commit()
    
    flash('Member and all associated data deleted.', 'success')
    return redirect(url_for('member_list'))

@app.route('/delete_trainer/<int:trainer_id>', methods=['POST'])
@login_required
@role_required(['admin'])
def delete_trainer(trainer_id):
    trainer = Trainer.query.get_or_404(trainer_id)
    user = User.query.get(trainer.user_id)
    
    # Delete related plans
    WorkoutPlan.query.filter_by(trainer_id=trainer.id).delete()
    
    db.session.delete(trainer)
    if user:
        db.session.delete(user)
        
    db.session.commit()
    
    # Reset auto-increment
    db.session.execute(db.text("ALTER TABLE user AUTO_INCREMENT = 1"))
    db.session.execute(db.text("ALTER TABLE trainer AUTO_INCREMENT = 1"))
    db.session.execute(db.text("ALTER TABLE workout_plan AUTO_INCREMENT = 1"))
    db.session.commit()
    
    flash('Trainer and all associated data deleted.', 'success')
    return redirect(url_for('trainer_list'))

@app.route('/approve_member/<int:member_id>', methods=['POST'])
@login_required
@role_required(['admin'])
def approve_member(member_id):
    member = Member.query.get_or_404(member_id)
    member.is_approved = True
    member.date_approved = get_ist_time()
    
    # Automatically record payment if a plan was chosen
    amount_recorded = 0
    duration_days = 30
    if member.plan_id:
        plan = MembershipPlan.query.get(member.plan_id)
        if plan:
            new_payment = Payment(member_id=member.id, amount=plan.price, status='Paid')
            db.session.add(new_payment)
            amount_recorded = plan.price
            duration_days = plan.duration_days
            
            # Set validity from approval day based on plan duration
            member.expiry_date = member.date_approved + timedelta(days=plan.duration_days)
            member.status = 'Active'
            
    db.session.commit()
    flash(f'Athlete {member.full_name} has been approved. The {duration_days}-day membership validity starts from today. Payment of ₹{amount_recorded} has been recorded.', 'success')
    return redirect(url_for('member_list'))

@app.route('/members')
@login_required
@role_required(['admin', 'trainer'])
@trainer_shift_required
def member_list():
    athletes = Member.query.all()
    return render_template('athletes_pool.html', athletes=athletes)

@app.route('/approve_trainer/<int:trainer_id>', methods=['POST'])
@login_required
@role_required(['admin'])
def approve_trainer(trainer_id):
    trainer = Trainer.query.get_or_404(trainer_id)
    trainer.is_approved = True
    db.session.commit()
    flash(f'Coach {trainer.full_name} has been approved and activated.', 'success')
    return redirect(url_for('trainer_list'))

@app.route('/reject_deletion/<int:user_id>', methods=['POST'])
@login_required
@role_required(['admin'])
def reject_deletion(user_id):
    user = User.query.get_or_404(user_id)
    user.deletion_requested = False
    db.session.commit()
    flash(f'Account removal request for {user.username} has been rejected.', 'info')
    if user.role == 'trainer':
        return redirect(url_for('trainer_list'))
    return redirect(url_for('member_list'))

@app.route('/admin/deletion_requests')
@login_required
@role_required(['admin'])
def deletion_requests():
    requests = User.query.filter_by(deletion_requested=True).all()
    return render_template('deletion_requests.html', requests=requests)

@app.route('/trainers')
@login_required
@role_required(['admin'])
def trainer_list():
    coaches = Trainer.query.all()
    return render_template('elite_coaches.html', coaches=coaches)

@app.route('/admin/plans')
@login_required
@role_required(['admin'])
def manage_plans():
    plans = MembershipPlan.query.all()
    return render_template('admin_plans.html', plans=plans)

@app.route('/admin/plans/edit/<int:plan_id>', methods=['GET', 'POST'])
@login_required
@role_required(['admin'])
def edit_plan(plan_id):
    plan = MembershipPlan.query.get_or_404(plan_id)
    if request.method == 'POST':
        plan.name = request.form.get('name')
        plan.price = request.form.get('price')
        plan.duration_days = int(request.form.get('duration_days', 30))
        plan.features = request.form.get('features')
        db.session.commit()
        flash('Membership plan updated successfully.', 'success')
        return redirect(url_for('manage_plans'))
    return render_template('edit_plan.html', plan=plan)

@app.route('/settings')
@login_required
def settings():
    return render_template('settings.html')

@app.route('/download_invoice/<int:payment_id>')
@login_required
@role_required(['admin', 'user'])
def download_invoice(payment_id):
    payment = Payment.query.get_or_404(payment_id)
    
    # Check permission
    if current_user.role == 'user':
        member = Member.query.filter_by(user_id=current_user.id).first()
        if not member or payment.member_id != member.id:
            flash('Unauthorized access to invoice.', 'danger')
            return redirect(url_for('view_payments'))
            
    buffer = io.BytesIO()
    p = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter

    # Header
    p.setFont("Helvetica-Bold", 24)
    p.drawCentredString(width/2, height - 1*inch, "NAMMUDE GYM")
    p.setFont("Helvetica", 12)
    p.drawCentredString(width/2, height - 1.3*inch, "Official Payment Invoice")
    
    # Invoice Box
    p.rect(0.5*inch, height - 4.5*inch, 7.5*inch, 3*inch)
    
    # Details
    p.setFont(f"{USE_FONT}-Bold" if USE_FONT != 'Arial' else USE_FONT, 14)
    p.drawString(1*inch, height - 2*inch, f"Invoice ID: #INV-{payment.id:04d}")
    p.setFont(USE_FONT, 12)
    p.drawString(1*inch, height - 2.3*inch, f"Date: {payment.payment_date.strftime('%B %d, %Y')}")
    
    p.line(1*inch, height - 2.5*inch, 7*inch, height - 2.5*inch)
    
    p.drawString(1*inch, height - 3*inch, f"Athlete Name: {payment.member.full_name.upper()}")
    p.drawString(1*inch, height - 3.3*inch, f"Membership Tier: {payment.member.plan.name.upper() if payment.member.plan else 'STANDARD'}")
    p.drawString(1*inch, height - 3.6*inch, f"Contact: {payment.member.phone or 'N/A'}")
    
    p.setFont(f"{USE_FONT}-Bold" if USE_FONT != 'Arial' else USE_FONT, 14)
    p.drawString(1*inch, height - 4.1*inch, f"Total Amount Paid: ₹ {payment.amount:.2f}")
    p.setFont(USE_FONT, 10)
    p.drawString(1*inch, height - 4.3*inch, f"Status: {payment.status.upper()}")
    
    # Footer
    p.setFont("Helvetica-Oblique", 10)
    p.drawCentredString(width/2, 1*inch, "Thank you for being part of NAMMUDE GYM. This is a computer-generated document.")
    
    p.showPage()
    p.save()
    
    buffer.seek(0)
    return send_file(buffer, as_attachment=True, download_name=f"Invoice_NAMMUDE_{payment.id}.pdf", mimetype='application/pdf')

@app.route('/admin/export_revenue')
@login_required
@role_required(['admin'])
def export_revenue():
    # Supports both range (from reports hub) and single date (from ledger)
    start_date_str = request.args.get('start_date')
    end_date_str = request.args.get('end_date')
    single_date_str = request.args.get('date')
    
    query = Payment.query
    range_label = "ALL TIME"
    
    if single_date_str:
        try:
            selected_date = datetime.strptime(single_date_str, '%Y-%m-%d').date()
            query = query.filter(db.func.date(Payment.payment_date) == selected_date)
            range_label = single_date_str
        except ValueError:
            pass
    elif start_date_str and end_date_str:
        try:
            start_dt = datetime.strptime(start_date_str, '%Y-%m-%d')
            end_dt = datetime.strptime(end_date_str, '%Y-%m-%d') + timedelta(days=1)
            query = query.filter(Payment.payment_date >= start_dt, Payment.payment_date < end_dt)
            range_label = f"{start_date_str} TO {end_date_str}"
        except ValueError:
            pass

    payments = query.all()
    total_revenue = sum(p.amount for p in payments)
    
    # Log the export
    try:
        start_date_log = None
        end_date_log = None
        
        # Use the strings that WERE actually used for filtering
        if single_date_str:
            try:
                start_date_log = datetime.strptime(single_date_str, '%Y-%m-%d').date()
                end_date_log = start_date_log
            except: pass
        elif start_date_str and end_date_str:
            try:
                start_date_log = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                end_date_log = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except: pass
            
        # Fallback to TODAY if no dates provided (matches Ledger default)
        if not start_date_log:
            start_date_log = get_ist_time().date()
            end_date_log = start_date_log

        log = ExportLog(
            report_type='Revenue',
            start_date=start_date_log,
            end_date=end_date_log,
            total_amount=total_revenue,
            performed_by=current_user.username if current_user.is_authenticated else 'System'
        )
        db.session.add(log)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        print(f"Logging System Failure: {e}")

    buffer = io.BytesIO()
    p = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter

    # Header
    p.setFont("Helvetica-Bold", 20)
    p.drawCentredString(width/2, height - 1*inch, "NAMMUDE GYM - REVENUE REPORT")
    p.setFont("Helvetica", 10)
    p.drawCentredString(width/2, height - 1.2*inch, f"PERIOD: {range_label}")
    p.drawCentredString(width/2, height - 1.4*inch, f"Generated on: {get_ist_time().strftime('%Y-%m-%d %I:%M %p')}")

    # Summary
    p.setFont(f"{USE_FONT}-Bold" if USE_FONT != 'Arial' else USE_FONT, 12)
    p.drawString(0.5*inch, height - 1.8*inch, f"Total Transactions: {len(payments)}")
    p.drawString(0.5*inch, height - 2.0*inch, f"Gross Revenue: ₹ {total_revenue:.2f}")
    
    # Table Header
    p.line(0.5*inch, height - 2.2*inch, 7.5*inch, height - 2.2*inch)
    p.setFont(f"{USE_FONT}-Bold" if USE_FONT != 'Arial' else USE_FONT, 10)
    p.drawString(0.5*inch, height - 2.4*inch, "ID")
    p.drawString(1.2*inch, height - 2.4*inch, "ATHLETE")
    p.drawString(3.5*inch, height - 2.4*inch, "DATE")
    p.drawString(5.5*inch, height - 2.4*inch, "AMOUNT")
    p.line(0.5*inch, height - 2.5*inch, 7.5*inch, height - 2.5*inch)
    
    # Rows
    y = height - 2.7*inch
    p.setFont(USE_FONT, 9)
    for pay in payments:
        if y < 1*inch:
            p.showPage()
            y = height - 1*inch
            p.setFont(f"{USE_FONT}-Bold" if USE_FONT != 'Arial' else USE_FONT, 10)
            p.drawString(0.5*inch, y, "ID")
            p.drawString(1.2*inch, y, "ATHLETE")
            p.drawString(3.5*inch, y, "DATE")
            p.drawString(5.5*inch, y, "AMOUNT")
            y -= 0.3*inch
            p.setFont(USE_FONT, 9)
            
        p.drawString(0.5*inch, y, f"#{pay.id:04d}")
        p.drawString(1.2*inch, y, pay.member.full_name[:30].upper())
        p.drawString(3.5*inch, y, pay.payment_date.strftime('%Y-%m-%d'))
        p.drawString(5.5*inch, y, f"₹ {pay.amount:.2f}")
        y -= 0.2*inch
        
    p.showPage()
    p.save()
    
    buffer.seek(0)
    return send_file(buffer, as_attachment=True, download_name=f"Revenue_Report_{get_ist_time().strftime('%Y%m%d')}.pdf", mimetype='application/pdf')

@app.route('/admin/export_history')
@login_required
@role_required(['admin'])
def export_history():
    logs = ExportLog.query.order_by(ExportLog.performed_at.desc()).all()
    return render_template('export_history.html', logs=logs)

@app.route('/admin/delete_export_log/<int:log_id>', methods=['POST'])
@login_required
@role_required(['admin'])
def delete_export_log(log_id):
    log = ExportLog.query.get_or_404(log_id)
    db.session.delete(log)
    db.session.commit()
    flash('PROTOCOL VIOLATION: Export record permanently deleted from security archives.', 'danger')
    return redirect(url_for('export_history'))

@app.route('/attendance')
@login_required
def attendance():
    # Get selected date from query params, default to today IST
    selected_date_str = request.args.get('date')
    if selected_date_str:
        try:
            selected_date = datetime.strptime(selected_date_str, '%Y-%m-%d').date()
        except ValueError:
            selected_date = get_ist_time().date()
    else:
        selected_date = get_ist_time().date()

    if current_user.role == 'user':
        member = Member.query.filter_by(user_id=current_user.id).first()
        records = Attendance.query.filter_by(member_id=member.id, date=selected_date).order_by(Attendance.check_in.desc()).all() if member else []
        active_session = Attendance.query.filter_by(member_id=member.id, check_out=None).first() if member else None
    elif current_user.role == 'trainer':
        trainer = Trainer.query.filter_by(user_id=current_user.id).first()
        # Trainers see member logs for today + their own shifts
        records = Attendance.query.filter_by(date=selected_date).order_by(Attendance.check_in.desc()).all()
        active_session = Attendance.query.filter_by(trainer_id=trainer.id, check_out=None).first() if trainer else None
    else:
        records = Attendance.query.filter_by(date=selected_date).order_by(Attendance.check_in.desc()).all()
        active_session = None

    members = Member.query.filter_by(is_approved=True).all() if current_user.role in ['admin', 'trainer'] else []
    return render_template('attendance.html', 
                           records=records, 
                           members=members, 
                           active_session=active_session, 
                           selected_date=selected_date.strftime('%Y-%m-%d'))

@app.route('/mark_check_in', methods=['POST'])
@login_required
@role_required(['admin', 'trainer'])
def mark_check_in():
    member_id = request.form.get('member_id')
    today = get_ist_time().date()
    
    # Shift check for Trainers
    if current_user.role == 'trainer':
        trainer = Trainer.query.filter_by(user_id=current_user.id).first()
        active_shift = Attendance.query.filter_by(trainer_id=trainer.id, date=today, check_out=None).first()
        
        # If checking in a member but no active shift
        if member_id and not active_shift:
            flash(' ERROR: YOU MUST COMMENCE YOUR SHIFT BEFORE MANAGING ATHLETE ATTENDANCE.', 'danger')
            return redirect(url_for('attendance'))

    # Check if a trainer is checking themselves in
    if not member_id and current_user.role == 'trainer':
        trainer = Trainer.query.filter_by(user_id=current_user.id).first()
        if trainer:
            already_in = Attendance.query.filter_by(trainer_id=trainer.id, check_out=None).first()
            if already_in:
                flash('You are already checked in for your shift.', 'warning')
                return redirect(url_for('attendance'))
            new_attendance = Attendance(trainer_id=trainer.id)
            db.session.add(new_attendance)
            db.session.commit()
            flash('Your coaching shift has officially commenced.', 'success')
            return redirect(url_for('dashboard'))

    # NEW PROTOCOL: Verify Booking or Scheduled Day for Members
    if member_id:
        member = Member.query.get(member_id)
        
        # 1. Check for a confirmed individual session booking for today
        confirmed_booking = Booking.query.filter_by(
            member_id=member_id, 
            booking_date=today, 
            status='Confirmed'
        ).first()
        
        # 2. Check if today is one of their chosen workout days (e.g., 'Monday, Wednesday')
        today_name = today.strftime('%A')
        is_scheduled_day = False
        if member and member.workout_days:
            scheduled_days = [d.strip() for d in member.workout_days.split(',')]
            if today_name in scheduled_days:
                is_scheduled_day = True
        
        if not confirmed_booking and not is_scheduled_day:
            flash(f' ERROR: NO AUTHORIZED SESSION DETECTED FOR {member.full_name.upper()} TODAY. ATTENDANCE IS RESTRICTED TO SCHEDULED DAYS OR CONFIRMED BOOKINGS ONLY.', 'danger')
            return redirect(url_for('attendance'))

    already_in = Attendance.query.filter_by(member_id=member_id, check_out=None).first()
    if already_in:
        flash('Athlete is already checked in.', 'warning')
        return redirect(url_for('attendance'))
        
    new_attendance = Attendance(member_id=member_id)
    db.session.add(new_attendance)
    db.session.commit()
    flash('Check-in recorded successfully for scheduled session!', 'success')
    return redirect(url_for('attendance'))

@app.route('/mark_check_out/<int:attendance_id>', methods=['POST'])
@login_required
@role_required(['admin', 'trainer'])
def mark_check_out(attendance_id):
    record = Attendance.query.get_or_404(attendance_id)
    
    # Authorization & Shift check for Trainers
    if current_user.role == 'trainer':
        trainer = Trainer.query.filter_by(user_id=current_user.id).first()
        active_shift = Attendance.query.filter_by(trainer_id=trainer.id, date=get_ist_time().date(), check_out=None).first()
        
        # Trainers can check out themselves ANYTIME
        if record.trainer_id and record.trainer_id == trainer.id:
            pass 
        # But checking out members requires an active shift
        elif not active_shift:
            flash(' ERROR: YOU MUST HAVE AN ACTIVE SHIFT TO MANAGE ATHLETE LOGS.', 'danger')
            return redirect(url_for('attendance'))
        
        if record.trainer_id and record.trainer_id != trainer.id:
            flash('You cannot check-out another coach.', 'danger')
            return redirect(url_for('attendance'))

    if not record.check_out:
        record.check_out = get_ist_time()
        db.session.commit()
        flash('Shift/Session recorded successfully!', 'success')
    return redirect(url_for('attendance'))

@app.route('/download_attendance')
@login_required
def download_attendance():
    start_date_str = request.args.get('start_date')
    end_date_str = request.args.get('end_date')
    
    query = Attendance.query
    range_label = "ALL TIME"
    
    if start_date_str and end_date_str:
        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            query = query.filter(Attendance.date >= start_date, Attendance.date <= end_date)
            range_label = f"{start_date_str} TO {end_date_str}"
        except ValueError:
            pass

    if current_user.role == 'user':
        member = Member.query.filter_by(user_id=current_user.id).first()
        records = query.filter_by(member_id=member.id).all() if member else []
        title = f"Attendance Report: {member.full_name.upper() if member else 'N/A'}"
    else:
        records = query.all()
        title = "NAMMUDE GYM - MASTER ATTENDANCE LOG"
        
    buffer = io.BytesIO()
    p = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter
    p.setFont(f"{USE_FONT}-Bold" if USE_FONT != 'Arial' else USE_FONT, 20)
    p.drawCentredString(width/2, height - 0.8*inch, title)
    p.setFont(USE_FONT, 10)
    p.drawCentredString(width/2, height - 1.1*inch, f"PERIOD: {range_label}")
    p.drawCentredString(width/2, height - 1.3*inch, f"Generated on: {get_ist_time().strftime('%Y-%m-%d %I:%M:%S %p')}")
    p.line(0.5*inch, height - 1.8*inch, 7.5*inch, height - 1.8*inch)
    p.setFont(f"{USE_FONT}-Bold" if USE_FONT != 'Arial' else USE_FONT, 10)
    p.drawString(0.5*inch, height - 2*inch, "DATE")
    p.drawString(1.5*inch, height - 2*inch, "ATHLETE")
    p.drawString(4*inch, height - 2*inch, "CHECK IN")
    p.drawString(5.5*inch, height - 2*inch, "CHECK OUT")
    p.drawString(7*inch, height - 2*inch, "DUR.")
    p.line(0.5*inch, height - 2.1*inch, 7.5*inch, height - 2.1*inch)
    y = height - 2.3*inch
    p.setFont(USE_FONT, 9)
    for rec in records:
        if y < 1*inch:
            p.showPage()
            y = height - 1*inch
            p.setFont(USE_FONT, 9)
        duration = "--"
        if rec.check_out:
            diff = rec.check_out - rec.check_in
            h, rem = divmod(diff.total_seconds(), 3600)
            m, s = divmod(rem, 60)
            duration = f"{int(h)}h {int(m)}m {int(s)}s"
        p.drawString(0.5*inch, y, rec.date.strftime('%Y-%m-%d'))
        p.drawString(1.5*inch, y, rec.member.full_name[:30].upper())
        p.drawString(4*inch, y, rec.check_in.strftime('%I:%M:%S %p'))
        p.drawString(5.5*inch, y, rec.check_out.strftime('%I:%M:%S %p') if rec.check_out else "Active")
        p.drawString(7*inch, y, duration)
        y -= 0.2*inch
    p.showPage()
    p.save()
    buffer.seek(0)
    return send_file(buffer, as_attachment=True, download_name="Attendance_Report.pdf", mimetype='application/pdf')

@app.route('/update_db')
def update_db_schema():
    try:
        # Check if status column exists
        from sqlalchemy import text
        db.session.execute(text("ALTER TABLE equipment ADD COLUMN status VARCHAR(20) DEFAULT 'Working'"))
        db.session.commit()
        return "Database updated successfully!"
    except Exception as e:
        db.session.rollback()
        return f"Error updating database: {e}"

@app.route('/equipment')
@login_required
@trainer_shift_required
def view_equipment():
    all_gear = Equipment.query.all()
    now = get_ist_time()
    
    # Enrich gear objects with real-time availability
    for gear in all_gear:
        # Fetch all overlapping confirmed/pending bookings for this gear today
        today_bookings = Booking.query.filter(
            Booking.equipment_id == gear.id,
            Booking.status.in_(['Confirmed', 'Pending']),
            Booking.booking_date == now.date()
        ).all()
        
        occupied_count = 0
        current_time = now.time()
        
        for b in today_bookings:
            # Handle normal slots (e.g. 10 AM to 1 PM) and overnight slots (e.g. 10 PM to 1 AM)
            if b.booking_time_from < b.booking_time_to:
                if b.booking_time_from <= current_time <= b.booking_time_to:
                    occupied_count += 1
            else:
                # Slot spans across midnight (e.g. 10 PM to 1 AM)
                if current_time >= b.booking_time_from or current_time <= b.booking_time_to:
                    occupied_count += 1
        
        gear.available_now = max(0, gear.quantity - occupied_count)
        
    return render_template('equipment.html', gear=all_gear)

@app.route('/add_equipment', methods=['POST'])
@login_required
@role_required(['admin', 'trainer'])
@trainer_shift_required
def add_equipment():
    name = request.form.get('name')
    description = request.form.get('description')
    quantity = int(request.form.get('quantity', 1))
    status = request.form.get('status', 'Working')
    
    img_filename = 'equipment_default.png'
    if 'image' in request.files:
        file = request.files['image']
        if file and file.filename != '' and allowed_file(file.filename):
            filename = secure_filename(file.filename)
            filename = f"equip_{get_ist_time().timestamp()}_{filename}"
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            img_filename = filename

    new_equip = Equipment(name=name, description=description, quantity=quantity, status=status, image_file=img_filename)
    db.session.add(new_equip)
    db.session.commit()
    flash(f'Equipment {name} added to the inventory with quantity {quantity}.', 'success')
    return redirect(url_for('view_equipment'))

@app.route('/edit_equipment/<int:equipment_id>', methods=['GET', 'POST'])
@login_required
@role_required(['admin'])
def edit_equipment(equipment_id):
    equip = Equipment.query.get_or_404(equipment_id)
    if request.method == 'POST':
        equip.name = request.form.get('name')
        equip.description = request.form.get('description')
        equip.quantity = int(request.form.get('quantity', 1))
        equip.status = request.form.get('status')
        
        if 'image' in request.files:
            file = request.files['image']
            if file and file.filename != '' and allowed_file(file.filename):
                filename = secure_filename(file.filename)
                filename = f"equip_{get_ist_time().timestamp()}_{filename}"
                file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
                equip.image_file = filename
                
        db.session.commit()
        flash(f'Inventory protocol for {equip.name} has been updated.', 'success')
        return redirect(url_for('view_equipment'))
    return render_template('edit_equipment.html', gear=equip)

@app.route('/toggle_equipment_status/<int:equipment_id>', methods=['POST'])
@login_required
@role_required(['admin', 'trainer'])
@trainer_shift_required
def toggle_equipment_status(equipment_id):
    equip = Equipment.query.get_or_404(equipment_id)
    if equip.status == 'Working':
        equip.status = 'Maintenance'
    else:
        equip.status = 'Working'
    db.session.commit()
    flash(f'Status for {equip.name} updated to {equip.status}.', 'success')
    return redirect(url_for('view_equipment'))

@app.route('/delete_equipment/<int:equipment_id>', methods=['POST'])
@login_required
@role_required(['admin'])
def delete_equipment(equipment_id):
    equip = Equipment.query.get_or_404(equipment_id)
    db.session.delete(equip)
    db.session.commit()
    flash('Equipment removed from inventory.', 'success')
    return redirect(url_for('view_equipment'))

@app.route('/reports')
@login_required
@role_required(['admin', 'trainer'])
@trainer_shift_required
def reports_hub():
    # Date filtering for reports
    start_date_str = request.args.get('start_date')
    end_date_str = request.args.get('end_date')
    today = get_ist_time().date()
    
    display_start = start_date_str or today.strftime('%Y-%m-%d')
    display_end = end_date_str or today.strftime('%Y-%m-%d')
    
    # Calculate filtered revenue
    query = Payment.query
    if start_date_str and end_date_str:
        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            # Include the entire end day by checking date only
            query = query.filter(db.func.date(Payment.payment_date) >= start_date, 
                                 db.func.date(Payment.payment_date) <= end_date)
        except ValueError:
            query = query.filter(db.func.date(Payment.payment_date) == today)
    else:
        query = query.filter(db.func.date(Payment.payment_date) == today)
    
    filtered_payments = query.all()
    period_revenue = sum(p.amount for p in filtered_payments)
    
    # Quick overall stats
    total_members = Member.query.count()
    today_sessions = Attendance.query.filter_by(date=today).count()
    
    # Fetch latest export logs for admin
    export_logs = ExportLog.query.order_by(ExportLog.performed_at.desc()).limit(10).all() if current_user.role == 'admin' else []
    
    return render_template('reports_hub.html', 
                           total_members=total_members, 
                           total_revenue=period_revenue, 
                           today_sessions=today_sessions,
                           export_logs=export_logs,
                           start_date=display_start,
                           end_date=display_end,
                           num_transactions=len(filtered_payments),
                           payments=filtered_payments)

@app.route('/delete_account', methods=['POST'])
@login_required
def delete_account():
    current_user.deletion_requested = True
    db.session.commit()
    flash('PROTOCOL VIOLATION: ACCOUNT REMOVAL REQUEST SUBMITTED FOR ADMIN AUTHORIZATION. IDENTITY WILL BE WIPED UPON APPROVAL.', 'danger')
    logout_user()
    return redirect(url_for('register'))
if __name__ == '__main__':
    app.run(debug=True)
