from flask import Flask, render_template, request, redirect, url_for, session, flash
import config
import mysql.connector as connector
from werkzeug.utils import secure_filename
import os
from ultralytics import YOLO
import bcrypt
from collections import Counter
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "fallback_secret_key_123")

# 🔹 Base directory (IMPORTANT FIX)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# 🔹 Paths
MODEL_PATH = os.path.join(BASE_DIR, "models", "model_weights", "best.pt")
STATIC_DIR = os.path.join(BASE_DIR, "static")

# 🔹 Debug check
print("Model Path:", MODEL_PATH)
print("Model Exists:", os.path.exists(MODEL_PATH))

if not os.path.exists(MODEL_PATH):
    raise FileNotFoundError(f"Model file not found at {MODEL_PATH}")

# 🔹 Load YOLO model
model = YOLO(MODEL_PATH)


# ---------------- DATABASE ---------------- #
def connect_to_db():
    try:
        connection = connector.connect(**config.mysql_credentials)
        return connection
    except connector.Error as e:
        print(f"DB Error: {e}")
        return None


# ---------------- ROUTES ---------------- #

@app.route('/')
def home():
    return render_template('index.html')


@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        data = [request.form.get(k) for k in
                ['name', 'password', 'email', 'vehicleId', 'phoneNumber', 'address', 'carBrand', 'carModel']]

        if not all(data):
            flash("All fields are required!", "error")
            return render_template('signup.html')

        name, password, email, vehicle_id, contact_number, address, car_brand, model_name = data

        hashed_password = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()

        conn = connect_to_db()
        if conn:
            try:
                with conn.cursor() as cursor:
                    cursor.execute("""
                        INSERT INTO user_info 
                        (name, password, email, vehicle_id, contact_number, address, car_brand, model)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                    """, (name, hashed_password, email, vehicle_id, contact_number, address, car_brand, model_name))
                    conn.commit()

                flash("Signup successful!", "success")
                return redirect(url_for('dashboard'))

            except connector.IntegrityError:
                flash("Email already exists.", "error")

        flash("Signup failed.", "error")

    return render_template('signup.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email')
        password = request.form.get('password')

        if not email or not password:
            flash("Email & password required", "error")
            return render_template('login.html')

        conn = connect_to_db()
        if conn:
            with conn.cursor(dictionary=True, buffered=True) as cursor:
                cursor.execute("SELECT password FROM user_info WHERE email=%s", (email,))
                result = cursor.fetchone()

                if result and bcrypt.checkpw(password.encode(), result['password'].encode()):
                    session['user_email'] = email
                    return redirect(url_for('dashboard'))

        flash("Invalid credentials", "error")

    return render_template('login.html')


@app.route('/logout')
def logout():
    session.pop('user_email', None)
    return redirect(url_for('login'))


# ---------------- DASHBOARD ---------------- #

@app.route('/dashboard', methods=['GET', 'POST'])
def dashboard():
    if request.method == 'POST':
        file = request.files.get('image')

        if not file:
            flash('Upload an image', 'error')
            return render_template('dashboard.html')

        filename = secure_filename(file.filename)

        if not filename.lower().endswith(('.png', '.jpg', '.jpeg')):
            flash('Invalid file type', 'error')
            return render_template('dashboard.html')

        # Save uploaded image
        upload_path = os.path.join(STATIC_DIR, "uploaded_image.jpg")
        file.save(upload_path)

        # YOLO Prediction
        results = model(upload_path)
        boxes = results[0].boxes

        class_ids = [int(box.cls.item()) for box in boxes]
        class_counts = Counter(class_ids)

        # Save detected image
        detected_path = os.path.join(STATIC_DIR, "detected_image.jpg")
        results[0].save(detected_path)

        # Auth check
        user_email = session.get('user_email')
        if not user_email:
            return redirect(url_for('login'))

        part_prices = get_part_prices(user_email, class_counts)

        return render_template(
            'estimate.html',
            original_image='uploaded_image.jpg',
            detected_image='detected_image.jpg',
            part_prices=part_prices
        )

    return render_template('dashboard.html')


# ---------------- LOGIC ---------------- #

def get_part_prices(email, class_counts):
    conn = connect_to_db()
    if not conn:
        return {}

    with conn.cursor(dictionary=True, buffered=True) as cursor:
        cursor.execute("SELECT car_brand, model FROM user_info WHERE email=%s", (email,))
        user = cursor.fetchone()

        if not user:
            return {}

        prices = {}

        for class_id, count in class_counts.items():
            part = get_part_name_from_id(class_id)

            if part:
                cursor.execute("""
                    SELECT price FROM car_models 
                    WHERE brand=%s AND model=%s AND part=%s
                """, (user['car_brand'], user['model'], part))

                result = cursor.fetchone()

                if result:
                    price = result['price']
                    prices[part] = {
                        'count': count,
                        'price': price,
                        'total': price * count
                    }

        return prices


def get_part_name_from_id(class_id):
    classes = ['Bonnet', 'Bumper', 'Dickey', 'Door', 'Fender', 'Light', 'Windshield']
    return classes[class_id] if 0 <= class_id < len(classes) else None


# ---------------- PROFILE ---------------- #

@app.route('/view_profile')
def view_profile():
    if 'user_email' not in session:
        return redirect(url_for('login'))

    conn = connect_to_db()
    with conn.cursor(dictionary=True) as cursor:
        cursor.execute("SELECT * FROM user_info WHERE email=%s", (session['user_email'],))
        user = cursor.fetchone()

    return render_template('view_profile.html', user_info=user)


@app.route('/edit_profile', methods=['GET', 'POST'])
def edit_profile():
    if 'user_email' not in session:
        return redirect(url_for('login'))

    conn = connect_to_db()

    if request.method == 'POST':
        with conn.cursor() as cursor:
            cursor.execute("""
                UPDATE user_info SET
                name=%s,email=%s,vehicle_id=%s,contact_number=%s,
                address=%s,car_brand=%s,model=%s
                WHERE email=%s
            """, (
                request.form['name'],
                request.form['email'],
                request.form['vehicleId'],
                request.form['phoneNumber'],
                request.form['address'],
                request.form['carBrand'],
                request.form['carModel'],
                session['user_email']
            ))
            conn.commit()

        session['user_email'] = request.form['email']
        return redirect(url_for('dashboard'))

    with conn.cursor(dictionary=True) as cursor:
        cursor.execute("SELECT * FROM user_info WHERE email=%s", (session['user_email'],))
        user = cursor.fetchone()

    return render_template('edit_profile.html', user_info=user)

# ---------------- STATIC PAGES ---------------- #

@app.route('/about')
def about():
    return render_template('about.html')


@app.route('/documentation')
def documentation():
    return render_template('documentation.html')
# ---------------- RUN ---------------- #

if __name__ == '__main__':
    app.run(debug=True)