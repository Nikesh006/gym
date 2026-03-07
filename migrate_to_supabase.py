import os
import mysql.connector
from sqlalchemy import create_engine, MetaData, Table, select, insert, inspect
from sqlalchemy.orm import sessionmaker
from app import app, db
from models import *
from flask_bcrypt import Bcrypt
# Supabase Transaction Pooler connection (more reliable for DNS/IPv6 issues)
# Password "Nikesh@##2006" -> "Nikesh%40%23%232006"
SUPABASE_URL = "postgresql://postgres.vgzzkkquqioasmbcovpf:Nikesh%40%23%232006@aws-1-ap-south-1.pooler.supabase.com:6543/postgres?sslmode=require"

def migrate():
    print(f"Connecting to Supabase at: {SUPABASE_URL.split('@')[1]}")
    # 1. Initialize Supabase Connection
    supabase_engine = create_engine(SUPABASE_URL)

    # 2. Create tables on Supabase using models metadata directly
    print("Verifying/Creating tables on Supabase...")
    try:
        # This uses the metadata from models.py to create tables on the new engine
        db.Model.metadata.create_all(supabase_engine)
        
        # Verify what tables actually exist now
        inspector = inspect(supabase_engine)
        existing_tables = inspector.get_table_names()
        print(f"Tables currently on Supabase: {existing_tables}")
    except Exception as e:
        print(f"Error creating tables on Supabase: {e}")
        return

    # 3. Connect to Local MySQL
    mysql_conn = mysql.connector.connect(
        host="localhost",
        user="root",
        password="Nikesh@2006",
        database="gym_management"
    )
    mysql_cursor = mysql_conn.cursor(dictionary=True)

    # 4. Tables to migrate (in order of dependencies)
    tables = [
        'user', 'membership_plan', 'member', 'trainer', 
        'workout_plan', 'payment', 'attendance', 'weight_log', 
        'booking', 'amenity', 'custom_plan', 'export_log', 
        'equipment', 'equipment_usage'
    ]

    bcrypt = Bcrypt()

    for table_name in tables:
        print(f"Migrating table: {table_name}...")
        
        metadata = MetaData()
        metadata.reflect(bind=supabase_engine)
        target_table = metadata.tables.get(table_name)
        
        if target_table is None:
            print(f"Error: Table '{table_name}' not found on Supabase.")
            continue

        # Get target column names
        target_columns = [c.name for c in target_table.columns]

        mysql_cursor.execute(f"SELECT * FROM {table_name}")
        rows = mysql_cursor.fetchall()
        
        if not rows:
            print(f"Table {table_name} is empty, skipping.")
            continue

        success_count = 0
        from datetime import time
        for row in rows:
            # 1. Security Patch: Hash passwords
            if table_name == 'user':
                raw_password = row['password']
                if len(raw_password) < 40: 
                    row['password'] = bcrypt.generate_password_hash(raw_password).decode('utf-8')

            # 2. Data Cleaning: Handle non-nullable Time columns for Booking
            if table_name == 'booking':
                if row.get('booking_time_from') is None:
                    row['booking_time_from'] = time(9, 0) # Default 9 AM
                if row.get('booking_time_to') is None:
                    row['booking_time_to'] = time(10, 0) # Default 10 AM

            # 3. Column Filtering: Only keep columns that exist in Supabase
            filtered_row = {k: v for k, v in row.items() if k in target_columns}

            # 4. Insertion with individual row error handling
            try:
                with supabase_engine.connect() as supabase_conn:
                    supabase_conn.execute(insert(target_table).values(filtered_row))
                    supabase_conn.commit()
                    success_count += 1
            except Exception as e:
                # Log and continue so one bad row doesn't stop the migration
                print(f"  Note: Skipping row ID {row.get('id')} in {table_name}: Data mismatch or duplicate.")
        
        print(f"Successfully migrated {success_count} rows to {table_name}.")

    mysql_cursor.close()
    mysql_conn.close()
    print("Migration complete!")

if __name__ == "__main__":
    migrate()
