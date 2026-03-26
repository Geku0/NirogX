from flask import Flask, render_template, request, jsonify, session, redirect, url_for
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3
import os
from datetime import datetime
import google.generativeai as genai
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "super_secret_key_change_in_production")
DB_NAME = "database.db"

# Configure the AI Model
genai.configure(api_key=os.environ.get("GEMINI_API_KEY"))

# Create the model instance with a detailed system instruction
model = genai.GenerativeModel(
    model_name="gemini-2.5-flash",
    system_instruction=(
        "You are a helpful and compassionate AI healthcare assistant acting as a doctor. "
        "Listen to the user's symptoms, provide general health advice, and "
        "ALWAYS remind the user that you are an AI and they should consult "
        "a real medical professional for serious concerns or formal diagnoses."
    )
)

def init_db():
    try:
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()

        # Create users table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        # Create health records table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS health_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                record_type TEXT NOT NULL,
                record_details TEXT NOT NULL,
                date_recorded DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (id)
            )
        ''')

        # Create chats table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS chats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                user_msg TEXT NOT NULL,
                bot_msg TEXT NOT NULL,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (id)
            )
        ''')
        
        # Update existing chats table to have a foreign key to users if not already present
        try:
            cursor.execute("ALTER TABLE chats ADD COLUMN user_id INTEGER REFERENCES users(id)")
        except sqlite3.OperationalError:
            pass # Column already exists, safe to ignore

        # Create symptom records table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS symptom_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                data_type TEXT NOT NULL,
                raw_input TEXT NOT NULL,
                ai_analysis TEXT NOT NULL,
                date_recorded DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (id)
            )
        ''')

        conn.commit()
        conn.close()
        print("Database initialized successfully.")
    except Exception as e:
        print(f"Error initializing database: {e}")

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/doc-assist')
def doc_assist():
    return render_template('doc_assist.html')

@app.route('/health-data')
def health_data():
    if 'user_id' not in session:
        # Redirect to index if not logged in so they see the login prompt
        return redirect(url_for('index'))
        
    user_id = session['user_id']
    records = []
    
    try:
        with sqlite3.connect(DB_NAME) as conn:
            # We want dictionary-like rows to access columns by name in template
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute('''
                SELECT record_type, record_details, date_recorded 
                FROM health_records 
                WHERE user_id = ? 
                ORDER BY date_recorded DESC 
                LIMIT 50
            ''', (user_id,))
            records = cursor.fetchall()
            
            # Format dates for better display
            formatted_records = []
            for r in records:
                try:
                    # SQLite stores datetime string, we can try to parse and format it
                    date_obj = datetime.strptime(r['date_recorded'][:10], '%Y-%m-%d')
                    nice_date = date_obj.strftime('%b %d, %Y')
                except Exception:
                    nice_date = r['date_recorded'][:10]
                    
                formatted_records.append({
                    'type': r['record_type'].replace('_', ' ').title(),
                    'measurement': r['record_details'],
                    'date': nice_date,
                    'raw_type': r['record_type']
                })
                
    except Exception as e:
        print(f"Error fetching records: {e}")
        
    return render_template('health_data.html', records=formatted_records)

@app.route('/api/health-data/manual', methods=['POST'])
def save_health_record():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized. Please login first.'}), 401
        
    data = request.json
    record_type = data.get('type')
    value = data.get('value')
    record_date = data.get('date')
    
    if not record_type or not value or not record_date:
        return jsonify({'error': 'Missing required fields'}), 400
        
    try:
        user_id = session['user_id']
        with sqlite3.connect(DB_NAME) as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO health_records (user_id, record_type, record_details, date_recorded)
                VALUES (?, ?, ?, ?)
            ''', (user_id, record_type, value, record_date))
            conn.commit()
            
        return jsonify({'message': 'Record saved successfully'}), 201
    except Exception as e:
        print(f"Error saving record: {e}")
        return jsonify({'error': 'Failed to save record'}), 500

@app.route('/api/health-data/charts')
def fetch_chart_data():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401
        
    user_id = session['user_id']
    
    # Initialize the structure for Chart.js
    chart_data = {
        'heart_rate': {'labels': [], 'values': []},
        'weight': {'labels': [], 'values': []},
        'blood_sugar': {'labels': [], 'values': []},
        'spo2': {'labels': [], 'values': []},
        'blood_pressure': {'labels': [], 'sysValues': [], 'diaValues': []}
    }
    
    try:
        with sqlite3.connect(DB_NAME) as conn:
            cursor = conn.cursor()
            # Fetch all records for the user, ordered oldest to newest (better for chronological charts)
            cursor.execute('''
                SELECT record_type, record_details, date_recorded 
                FROM health_records 
                WHERE user_id = ? 
                ORDER BY date_recorded ASC
            ''', (user_id,))
            records = cursor.fetchall()
            
            for r in records:
                r_type, r_val, r_date = r
                
                # Format Date
                try:
                    date_obj = datetime.strptime(r_date[:10], '%Y-%m-%d')
                    nice_date = date_obj.strftime('%b %d')
                except Exception:
                    nice_date = r_date[:10]
                    
                # Parse Values safely
                if r_type in ['heart_rate', 'weight', 'blood_sugar', 'spo2']:
                    try:
                        # Extract just the number (e.g., '75 bpm' -> 75)
                        numeric_val = float(''.join(filter(lambda x: x.isdigit() or x == '.', r_val)))
                        chart_data[r_type]['labels'].append(nice_date)
                        chart_data[r_type]['values'].append(numeric_val)
                    except ValueError:
                        pass
                elif r_type == 'blood_pressure':
                    try:
                        # Expecting format '120/80'
                        parts = r_val.replace('mmHg', '').strip().split('/')
                        if len(parts) == 2:
                            sys_val = float(parts[0])
                            dia_val = float(parts[1])
                            chart_data['blood_pressure']['labels'].append(nice_date)
                            chart_data['blood_pressure']['sysValues'].append(sys_val)
                            chart_data['blood_pressure']['diaValues'].append(dia_val)
                    except ValueError:
                        pass
                        
    except Exception as e:
        print(f"Error compiling chart data: {e}")
        return jsonify({'error': 'Internal Server Error'}), 500
        
    return jsonify(chart_data)

@app.route('/api/analyze/symptoms', methods=['POST'])
def analyze_symptoms():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized. Please login first.'}), 401
        
    data = request.json
    symptoms = data.get('symptoms', '')
    if not symptoms:
        return jsonify({'error': 'No symptoms provided.'}), 400
        
    try:
        user_id = session['user_id']
        
        # Ask Gemini to analyze
        prompt = f"The user is reporting the following symptoms: '{symptoms}'. Provide a brief, compassionate analysis of these symptoms, suggest possible common causes, and ALWAYS remind them to consult a formal doctor. Keep it under 4 paragraphs."
        response = model.generate_content(prompt)
        ai_response = response.text
        
        # Save to DB
        with sqlite3.connect(DB_NAME) as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO symptom_records (user_id, data_type, raw_input, ai_analysis)
                VALUES (?, ?, ?, ?)
            ''', (user_id, 'symptom_text', symptoms, ai_response))
            conn.commit()
            
        return jsonify({'analysis': ai_response}), 200
        
    except Exception as e:
        print(f"Error analyzing symptoms: {e}")
        return jsonify({'error': 'AI analysis failed.'}), 500

@app.route('/api/analyze/prescription', methods=['POST'])
def analyze_prescription():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized. Please login first.'}), 401
        
    try:
        user_id = session['user_id']
        
        # Simulate processing an uploaded file using Gemini Multimodal (placeholder logic for demo)
        filename = "prescription_upload.png" 
        ai_response = "Image analysis simulation complete: Based on the uploaded prescription, it appears you have been prescribed 500mg Amoxicillin to be taken twice daily for 7 days. Please ensure you complete the full course as directed by your physician."
        
        # Save to DB
        with sqlite3.connect(DB_NAME) as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO symptom_records (user_id, data_type, raw_input, ai_analysis)
                VALUES (?, ?, ?, ?)
            ''', (user_id, 'prescription_image', filename, ai_response))
            conn.commit()
            
        return jsonify({'analysis': ai_response}), 200
        
    except Exception as e:
        print(f"Error analyzing prescription: {e}")
        return jsonify({'error': 'AI analysis failed.'}), 500

@app.route('/api/symptom-records', methods=['GET'])
def get_symptom_records():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized. Please login first.'}), 401
    
    try:
        user_id = session['user_id']
        with sqlite3.connect(DB_NAME) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute('''
                SELECT data_type, raw_input, ai_analysis, date_recorded 
                FROM symptom_records 
                WHERE user_id = ? 
                ORDER BY date_recorded DESC
            ''', (user_id,))
            records = cursor.fetchall()
            
            # Format records to list of dicts
            formatted_records = []
            for r in records:
                formatted_records.append({
                    'data_type': r['data_type'],
                    'raw_input': r['raw_input'],
                    'ai_analysis': r['ai_analysis'],
                    'date_recorded': r['date_recorded']
                })
        return jsonify(formatted_records), 200
        
    except Exception as e:
        print(f"Error fetching symptom records: {e}")
        return jsonify({'error': 'Failed to fetch records.'}), 500

@app.route('/api/signup', methods=['POST'])
def signup():
    data = request.json
    username = data.get('username')
    password = data.get('password')
    
    if not username or not password:
        return jsonify({'error': 'Username and password are required'}), 400
        
    try:
        with sqlite3.connect(DB_NAME) as conn:
            cursor = conn.cursor()
            # Check if user already exists
            cursor.execute("SELECT id FROM users WHERE username = ?", (username,))
            if cursor.fetchone():
                return jsonify({'error': 'Username already exists'}), 409
                
            hashed_password = generate_password_hash(password)
            cursor.execute("INSERT INTO users (username, password_hash) VALUES (?, ?)", (username, hashed_password))
            conn.commit()
            return jsonify({'message': 'User created successfully'}), 201
    except Exception as e:
        print(f"Error during signup: {e}")
        return jsonify({'error': 'An error occurred during signup'}), 500

@app.route('/api/login', methods=['POST'])
def login():
    data = request.json
    username = data.get('username')
    password = data.get('password')
    
    if not username or not password:
        return jsonify({'error': 'Username and password are required'}), 400
        
    try:
        with sqlite3.connect(DB_NAME) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, password_hash FROM users WHERE username = ?", (username,))
            user = cursor.fetchone()
            
            if user and check_password_hash(user[1], password):
                session['user_id'] = user[0]
                session['username'] = username
                return jsonify({'message': 'Login successful'})
            else:
                return jsonify({'error': 'Invalid username or password'}), 401
    except Exception as e:
        print(f"Error during login: {e}")
        return jsonify({'error': 'An error occurred during login'}), 500

@app.route('/api/logout', methods=['POST'])
def logout():
    session.pop('user_id', None)
    session.pop('username', None)
    return jsonify({'message': 'Logged out successfully'})

@app.route('/ask', methods=['POST'])
def ask():
    try:
        user_input = request.json.get('message', '').strip()
        if not user_input:
            return jsonify({'response': 'Please enter a query.'})

        # --- AI Logic using Google Gemini ---
        try:
            # Send the user's message to the AI
            chat_response = model.generate_content(user_input)
            response = chat_response.text
        except Exception as api_error:
            print(f"AI API Error: {api_error}")
            response = "I'm having trouble connecting to my medical database. Please try again later."
        # --------------------------------------------------------

        # Store in Database
        user_id = session.get('user_id')
        with sqlite3.connect(DB_NAME) as conn:
            cursor = conn.cursor()
            cursor.execute("INSERT INTO chats (user_id, user_msg, bot_msg) VALUES (?, ?, ?)", (user_id, user_input, response))
            conn.commit()

        return jsonify({'response': response})

    except Exception as e:
        print(f"Error processing request: {e}")
        return jsonify({'response': 'An error occurred. Please try again.'}), 500

if __name__ == '__main__':
    init_db()
    app.run(debug=True)
