from flask import Flask, render_template, request, jsonify
import sqlite3
import os
import google.generativeai as genai
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

app = Flask(__name__)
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
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS chats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_msg TEXT NOT NULL,
                bot_msg TEXT NOT NULL,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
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
        with sqlite3.connect(DB_NAME) as conn:
            cursor = conn.cursor()
            cursor.execute("INSERT INTO chats (user_msg, bot_msg) VALUES (?, ?)", (user_input, response))
            conn.commit()

        return jsonify({'response': response})

    except Exception as e:
        print(f"Error processing request: {e}")
        return jsonify({'response': 'An error occurred. Please try again.'}), 500

if __name__ == '__main__':
    init_db()
    app.run(debug=True)
