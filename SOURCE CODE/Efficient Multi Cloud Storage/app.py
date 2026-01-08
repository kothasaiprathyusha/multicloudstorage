from flask import Flask, render_template, request, redirect, flash, send_file, session
import pymysql, datetime, io 
from cryptography.fernet import Fernet

app = Flask(__name__)
app.secret_key = "123456789"


# --- Global DB connection ---
db = None
cursor = None

# --- Function to initialize database and tables ---
def init_db():
    global db, cursor

    # Connect to MySQL server (without specifying DB)
    db = pymysql.connect(
        host="localhost",
        user="root",
        password="root"  # your MySQL password
    )
    cursor = db.cursor()

    # Create database if not exists
    cursor.execute("CREATE DATABASE IF NOT EXISTS multi_cloud_db2")
    db.commit()

    # Connect to the newly created database
    db.select_db("multi_cloud_db2")

    # Create owner table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS owner (
        id INT AUTO_INCREMENT PRIMARY KEY,
        name VARCHAR(100),
        email VARCHAR(100) UNIQUE,
        password VARCHAR(100)
    )
    """)
    db.commit()

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS cloud_status (
        cloud_name VARCHAR(20) PRIMARY KEY,
        status VARCHAR(10),
        last_updated DATETIME
    )
    """)
    db.commit()
    
    # Initialize default cloud statuses (only if empty)
    cursor.execute("SELECT COUNT(*) FROM cloud_status")
    count = cursor.fetchone()[0]

    if count == 0:
        cursor.execute("""
        INSERT INTO cloud_status (cloud_name, status, last_updated)
        VALUES 
        ('Cloud1', 'OFF', NOW()),
        ('Cloud2', 'OFF', NOW())
        """)
        db.commit()
        print("✅ Cloud status table initialized with Cloud1 and Cloud2 (OFF).")
    else:
        print("✅ Cloud status table already initialized.")

    # Create cloud1_files table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS cloud1_files (
        id INT AUTO_INCREMENT PRIMARY KEY,
        filename VARCHAR(255),
        filedata LONGBLOB,
        owner_id INT,
        upload_time DATETIME,
        replicated BOOLEAN DEFAULT 0,
        encryption_key varchar(255) DEFAULT NULL,
        FOREIGN KEY (owner_id) REFERENCES owner(id)
    )
    """)
    db.commit()

    # Create cloud2_files table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS cloud2_files (
        id INT AUTO_INCREMENT PRIMARY KEY,
        filename VARCHAR(255),
        filedata LONGBLOB,
        owner_id INT,
        upload_time DATETIME,
        encryption_key varchar(255) DEFAULT NULL,
        FOREIGN KEY (owner_id) REFERENCES owner(id)
    )
    """)
    db.commit()

    # Create replication_log table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS replication_log (
        id INT AUTO_INCREMENT PRIMARY KEY,
        file_id INT,
        from_cloud VARCHAR(20),
        to_cloud VARCHAR(20),
        status VARCHAR(10),
        timestamp DATETIME,
        FOREIGN KEY (file_id) REFERENCES cloud1_files(id)
    )
    """)
    db.commit()

    print("Database and tables initialized successfully!")

def get_db_cursor():
    db = pymysql.connect(
        host="localhost",
        user="root",
        password="root",
        database="multi_cloud_db2",
        cursorclass=pymysql.cursors.DictCursor,
    )
    cursor = db.cursor()
    return db, cursor

# ---------- Helper Functions ----------
def get_cloud_status(cloud_name):
    db, cursor = get_db_cursor()
    cursor.execute("SELECT status FROM cloud_status WHERE cloud_name=%s", (cloud_name,))
    result = cursor.fetchone()
    db.close()
    return result['status'] if result else "OFF"


# ---------- Replication Functions ----------

# Cloud1 → Cloud2
def replicate_pending_files():
    db, cursor = get_db_cursor()
    cursor.execute("SELECT id, filename, filedata, owner_id, upload_time , encryption_key FROM cloud1_files WHERE replicated=0")
    files = cursor.fetchall()
    
    messages = []

    for file in files:
        file_id = file['id']
        filename = file['filename']
        filedata = file['filedata']
        owner_id = file['owner_id']
        upload_time = file['upload_time']

        messages.append(f"Replicating '{filename}' from Cloud1 → Cloud2...")
        cursor.execute("""
        INSERT INTO cloud2_files(filename, filedata, owner_id, upload_time, encryption_key)
        VALUES (%s,%s,%s,%s,%s) """, (filename, filedata, owner_id, upload_time, file['encryption_key']))

        cursor.execute("UPDATE cloud1_files SET replicated=1 WHERE id=%s", (file_id,))
        cursor.execute("INSERT INTO replication_log(file_id, from_cloud, to_cloud, status, timestamp) VALUES (%s,%s,%s,%s,%s)",
                    (file_id, 'Cloud1', 'Cloud2', 'Success', datetime.datetime.now()))
    db.commit()
    db.close()
    return messages

# Cloud2 → Cloud1
def replicate_reverse_pending_files():
    db, cursor = get_db_cursor()
    cursor.execute("SELECT id, filename, filedata, owner_id, upload_time, encryption_key FROM cloud2_files WHERE filename NOT IN (SELECT filename FROM cloud1_files)")
    files = cursor.fetchall()
    messages = []
    for file in files:
        file_id = file['id']
        filename = file['filename']
        filedata = file['filedata']
        owner_id = file['owner_id']
        upload_time = file['upload_time']
        messages.append(f"Replicating '{filename}' from Cloud2 → Cloud1...")
        cursor.execute("""
        INSERT INTO cloud1_files(filename, filedata, owner_id, upload_time, replicated, encryption_key)
        VALUES (%s,%s,%s,%s,%s,%s) """, (filename, filedata, owner_id, upload_time, True, file['encryption_key']))
        cursor.execute("INSERT INTO replication_log(file_id, from_cloud, to_cloud, status, timestamp) VALUES (%s,%s,%s,%s,%s)",
                    (file_id, 'Cloud2', 'Cloud1', 'Success', datetime.datetime.now()))
    db.commit()
    db.close()
    return messages

@app.route('/')
def index():
    return render_template("index.html")

@app.route('/owner_register', methods=['GET', 'POST'])
def owner_register():
    if request.method == 'POST':
        name = request.form['name']
        email = request.form['email']
        password = request.form['password']
        db, cursor = get_db_cursor()

        cursor.execute("SELECT * FROM owner WHERE email=%s", (email,))
        account = cursor.fetchone()
        if account:
            flash("Email already registered!", "danger")
            return redirect('/owner_register')

        cursor.execute("INSERT INTO owner (name, email, password) VALUES (%s, %s, %s)",
                       (name, email, password))
        db.commit()
        flash("Registration successful! Please login.", "success")
        return redirect('/owner_login')
    
    return render_template("owner_registration.html")

@app.route('/owner_login', methods=['GET', 'POST'])
def owner_login():
    if request.method == 'POST':
        email = request.form['email']
        password = request.form['password']
        db, cursor = get_db_cursor()
        cursor.execute("SELECT * FROM owner WHERE email=%s AND password=%s", (email, password))
        account = cursor.fetchone()

        if account:
            session['owner'] = {
                'id': account['id'],
                'name': account['name'],
                'email': account['email']
            }
            flash("Login successful!", "success")
            return redirect('/owner_dashboard')
        else:
            flash("Invalid email or password!", "danger")
            return redirect('/owner_login')

    return render_template("owner_login.html")
@app.route('/owner_dashboard')
def owner_dashboard():
    if 'owner' in session:
        owner = session['owner']
        db, cursor = get_db_cursor()

        # Fetch files from cloud1_files
        cursor.execute("SELECT id, filename, replicated, upload_time,encryption_key  FROM cloud1_files WHERE owner_id=%s", (owner['id'],))
        cloud1_files = cursor.fetchall()

        # Fetch files from cloud2_files that are not in cloud1
        cursor.execute("""
            SELECT id, filename, upload_time ,encryption_key 
            FROM cloud2_files 
            WHERE owner_id=%s AND filename NOT IN (SELECT filename FROM cloud1_files WHERE owner_id=%s)
        """, (owner['id'], owner['id']))
        cloud2_files = cursor.fetchall()

        files = []

        # Process cloud1 files
        for f in cloud1_files:
            files.append({
                'id': f['id'],
                'filename': f['filename'],
                'replicated': bool(f['replicated']),
                'upload_time': f['upload_time'].strftime('%Y-%m-%d %H:%M:%S'),
                'stored_in': 'Cloud1' + (', Cloud2' if f['replicated'] else ''),
                'encryption_key': f.get('encryption_key', '')
            })            

        # Process cloud2-only files
        for f in cloud2_files:
            # Check if it exists in cloud1_files
            cursor.execute("SELECT id FROM cloud1_files WHERE filename=%s AND owner_id=%s", (f['filename'], owner['id']))
            exists_in_cloud1 = cursor.fetchone() is not None

            files.append({
                'id': f['id'],
                'filename': f['filename'],
                'replicated': exists_in_cloud1,  # only True if actually replicated
                'upload_time': f['upload_time'].strftime('%Y-%m-%d %H:%M:%S'),
                'stored_in': 'Cloud2' + (', Cloud1' if exists_in_cloud1 else ''),
                'encryption_key': f.get('encryption_key', '')
            })

        cloud1_status = get_cloud_status("Cloud1")
        cloud2_status = get_cloud_status("Cloud2")

        db.close()
        return render_template("owner_dashboard.html", files=files,
                               cloud1_status=cloud1_status, cloud2_status=cloud2_status, owner=owner)
    else:
        flash("Please login first!", "warning")
        return redirect('/owner_login')

@app.route('/upload', methods=['POST'])
def upload():
    file = request.files['file']
    owner_id = session['owner']['id']
    filename = file.filename
    filedata = file.read()

    # Generate key and encrypt
    key = Fernet.generate_key()
    fernet = Fernet(key)
    encrypted_data = fernet.encrypt(filedata)
    upload_time = datetime.datetime.now()

    cloud1 = get_cloud_status("Cloud1")
    cloud2 = get_cloud_status("Cloud2")

    stored_in = []

    try:
        db, cursor = get_db_cursor()
        if cloud1 == "ON":
            cursor.execute("""
                INSERT INTO cloud1_files(filename, filedata, owner_id, upload_time, replicated, encryption_key)
                VALUES (%s,%s,%s,%s,%s,%s)
            """, (filename, encrypted_data, owner_id, upload_time, False, key.decode()))
            file_id = cursor.lastrowid
            stored_in.append("Cloud1 ✅")

            if cloud2 == "ON":
                cursor.execute("""
                    INSERT INTO cloud2_files(filename, filedata, owner_id, upload_time, encryption_key)
                    VALUES (%s,%s,%s,%s,%s)
                """, (filename, encrypted_data, owner_id, upload_time, key.decode()))
                cursor.execute("UPDATE cloud1_files SET replicated=1 WHERE id=%s", (file_id,))
                cursor.execute("""
                    INSERT INTO replication_log(file_id, from_cloud, to_cloud, status, timestamp)
                    VALUES (%s,%s,%s,%s,%s)
                """, (file_id, 'Cloud1', 'Cloud2', 'Success', upload_time))
                stored_in.append("Cloud2 ✅")

        elif cloud2 == "ON":
            cursor.execute("""
                INSERT INTO cloud2_files(filename, filedata, owner_id, upload_time, encryption_key)
                VALUES (%s,%s,%s,%s,%s)
            """, (filename, encrypted_data, owner_id, upload_time, key.decode()))
            stored_in.append("Cloud2 ✅")
        else:
            flash("❌ Both Clouds are OFF — cannot upload right now!", "danger")
            return redirect('/owner_dashboard')

        db.commit()
        flash(f"✅ File '{filename}' encrypted and stored in: {', '.join(stored_in)} | Encryption Key: {key.decode()}", "success")

    except Exception as e:
        flash(f"⚠️ Upload failed: {str(e)}", "danger")
        if db:
            db.rollback()
    finally:
        if db:
            db.close()

    return redirect('/owner_dashboard')


@app.route('/cloud_files')
def cloud_files():
    if 'owner' in session:
        owner = session['owner']
        db, cursor = get_db_cursor()

        # Fetch Cloud1 files
        cursor.execute("SELECT id, filename, replicated, upload_time, encryption_key FROM cloud1_files WHERE owner_id=%s", (owner['id'],))
        cloud1_files = cursor.fetchall()

        # Fetch Cloud2 files
        cursor.execute("SELECT id, filename, upload_time, encryption_key FROM cloud2_files WHERE owner_id=%s", (owner['id'],))
        cloud2_files = cursor.fetchall()

        db.close()
        return render_template("cloud_files.html", cloud1_files=cloud1_files, cloud2_files=cloud2_files)
    else:
        flash("Please login first!", "warning")
        return redirect('/owner_login')
    
@app.route('/secure_download', methods=['POST'])
def secure_download():
    filename = request.form['filename']
    key = request.form['key']

    db, cursor = get_db_cursor()

    # Determine which cloud is ON
    cloud1 = get_cloud_status("Cloud1")
    cloud2 = get_cloud_status("Cloud2")

    result = None
    if cloud1 == "ON":
        cursor.execute("SELECT filedata, encryption_key FROM cloud1_files WHERE filename=%s", (filename,))
        result = cursor.fetchone()
    elif cloud2 == "ON":
        cursor.execute("SELECT filedata, encryption_key FROM cloud2_files WHERE filename=%s", (filename,))
        result = cursor.fetchone()
    else:
        flash("❌ Both Clouds are OFF", "danger")
        db.close()
        return redirect('/owner_dashboard')

    db.close()

    if not result:
        flash("❌ File not found!", "danger")
        return redirect('/owner_dashboard')

    stored_key = result.get('encryption_key')
    if not stored_key:
        flash("⚠️ No encryption key found for this file!", "danger")
        return redirect('/owner_dashboard')

    if key.strip() != stored_key.strip():
        flash("❌ Invalid decryption key!", "danger")
        return redirect('/owner_dashboard')

    try:
        fernet = Fernet(key.encode())
        decrypted_data = fernet.decrypt(result['filedata'])
        return send_file(
            io.BytesIO(decrypted_data),
            as_attachment=True,
            download_name=filename
        )
    except Exception as e:
        print("Decryption error:", e)
        flash("⚠️ Decryption failed!", "danger")
        return redirect('/owner_dashboard')



@app.route('/delete/<filename>', methods=['POST'])
def delete_file(filename):
    owner_id = session['owner']['id']
    db, cursor = get_db_cursor()
    cursor.execute("DELETE FROM replication_log WHERE file_id = (SELECT id FROM cloud1_files WHERE filename=%s AND owner_id=%s)", (filename, owner_id))
    # Delete from Cloud1 if exists
    cursor.execute("DELETE FROM cloud1_files WHERE filename=%s AND owner_id=%s", (filename, owner_id))
    # Delete from Cloud2 if exists
    cursor.execute("DELETE FROM cloud2_files WHERE filename=%s AND owner_id=%s", (filename, owner_id))
    # Delete related replication logs
    cursor.execute("""
        DELETE FROM replication_log 
        WHERE file_id IN (SELECT id FROM cloud1_files WHERE filename=%s)
    """, (filename,))

    db.commit()
    db.close()
    flash(f"🗑️ File '{filename}' deleted successfully!", "success")
    return redirect('/cloud_files')

# Toggle cloud ON/OFF
@app.route('/toggle/<cloud_name>')
def toggle_cloud(cloud_name):
    db , cursor = get_db_cursor()
    cursor.execute("SELECT status FROM cloud_status WHERE cloud_name=%s", (cloud_name,))
    current = cursor.fetchone()['status']
    new_status = "OFF" if current == "ON" else "ON"
    cursor.execute("UPDATE cloud_status SET status=%s, last_updated=%s WHERE cloud_name=%s",
                (new_status, datetime.datetime.now(), cloud_name))
    db.commit()
    db.close()
    
    # When cloud turns ON → trigger replication
    replication_messages = []
    if new_status == "ON":
        if cloud_name == "Cloud2":
            replication_messages = replicate_pending_files()
        elif cloud_name == "Cloud1":
            replication_messages = replicate_reverse_pending_files()

    for msg in replication_messages:
        flash(msg, "info")
    # Redirect back to the referring page (or homepage if referrer missing)
    return redirect(request.referrer or '/')

# Download file (fetch from available cloud)
@app.route('/download/<filename>')
def download(filename):
    db , cursor = get_db_cursor()

    cloud1 = get_cloud_status("Cloud1")
    cloud2 = get_cloud_status("Cloud2")

    if cloud1 == "ON":
        cursor.execute("SELECT filedata FROM cloud1_files WHERE filename=%s", (filename,))
        result = cursor.fetchone()
    elif cloud2 == "ON":
        cursor.execute("SELECT filedata FROM cloud2_files WHERE filename=%s", (filename,))
        result = cursor.fetchone()
    else:
        return "❌ Both Clouds are OFF"
    
    db.close()
    if result:
        return send_file(io.BytesIO(result['filedata']), as_attachment=True, download_name=filename)

    return "❌ File not found"

@app.route('/cloud1_login', methods=['GET', 'POST'])
def cloud1_login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']

        if username=='cloud1' and password=='cloud1':
            return redirect('/cloud1')
        else:
            flash("Invalid email or password!", "danger")
            return redirect('/cloud1_login')

    return render_template("cloud1_login.html")

@app.route('/cloud1')
def cloud1_dashboard():
    db, cursor = get_db_cursor()

    # Fetch all Cloud1 files
    cursor.execute("SELECT * FROM cloud1_files ORDER BY upload_time DESC")
    files = cursor.fetchall()

    # Fetch unreplicated files (pending replication)
    cursor.execute("SELECT * FROM cloud1_files WHERE replicated=0 ORDER BY upload_time DESC")
    pending_files = cursor.fetchall()

    # Fetch cloud status with last_updated
    cursor.execute("SELECT status, last_updated FROM cloud_status WHERE cloud_name='Cloud1'")
    result = cursor.fetchone()
    status = result['status']
    last_updated = result['last_updated'].strftime('%Y-%m-%d %H:%M:%S') if result['last_updated'] else 'N/A'

    total_files = len(files)
    replicated_count = sum(1 for f in files if f['replicated'])
    non_replicated_count = total_files - replicated_count

    db.close()

    return render_template(
        "cloud1_dashboard.html",
        files=files,
        pending_files=pending_files,
        cloud_status=status,
        last_updated=last_updated,
        total_files=total_files,
        replicated_count=replicated_count,
        non_replicated_count=non_replicated_count
    )


@app.route('/cloud2_login', methods=['GET', 'POST'])
def cloud2_login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']

        if username=='cloud2' and password=='cloud2':
            return redirect('/cloud2')
        else:
            flash("Invalid email or password!", "danger")
            return redirect('/cloud2_login')

    return render_template("cloud2_login.html")

@app.route('/cloud2')
def cloud2_dashboard():
    db, cursor = get_db_cursor()

    # All Cloud2 files
    cursor.execute("SELECT * FROM cloud2_files ORDER BY upload_time DESC")
    files = cursor.fetchall()

    # Pending replication (files not in Cloud1)
    cursor.execute("""
        SELECT * FROM cloud2_files 
        WHERE filename NOT IN (SELECT filename FROM cloud1_files)
        ORDER BY upload_time DESC
    """)
    pending_files = cursor.fetchall()

    # Cloud2 status
    cursor.execute("SELECT status, last_updated FROM cloud_status WHERE cloud_name='Cloud2'")
    result = cursor.fetchone()
    status = result['status']
    last_updated = result['last_updated'].strftime('%Y-%m-%d %H:%M:%S') if result['last_updated'] else 'N/A'

    total_files = len(files)
    replicated_count = total_files - len(pending_files)
    non_replicated_count = len(pending_files)

    # Prepare files list with replicated info
    file_list = []
    for f in files:
        cursor.execute("SELECT id FROM cloud1_files WHERE filename=%s", (f['filename'],))
        exists_in_cloud1 = cursor.fetchone() is not None
        file_list.append({
            'id': f['id'],
            'filename': f['filename'],
            'owner_id': f['owner_id'],
            'upload_time': f['upload_time'].strftime('%Y-%m-%d %H:%M:%S'),
            'replicated': exists_in_cloud1
        })

    db.close()
    return render_template(
        "cloud2_dashboard.html",
        files=file_list,
        pending_files=pending_files,
        cloud_status=status,
        last_updated=last_updated,
        total_files=total_files,
        replicated_count=replicated_count,
        non_replicated_count=non_replicated_count
    )

@app.route('/admin_login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']

        if username=='admin' and password=='admin':
            return redirect('/admin_dashboard')
        else:
            flash("Invalid email or password!", "danger")
            return redirect('/admin_login')

    return render_template("admin_login.html")

@app.route('/admin_dashboard')
def admin_dashboard():
    db, cursor = get_db_cursor()

    # --- Fetch cloud statuses ---
    cursor.execute("SELECT status, last_updated FROM cloud_status WHERE cloud_name='Cloud1'")
    cloud1 = cursor.fetchone()
    cloud1_status = cloud1['status'] if cloud1 else 'OFF'
    cloud1_last_updated = cloud1['last_updated'].strftime('%Y-%m-%d %H:%M:%S') if cloud1 and cloud1['last_updated'] else 'N/A'

    cursor.execute("SELECT status, last_updated FROM cloud_status WHERE cloud_name='Cloud2'")
    cloud2 = cursor.fetchone()
    cloud2_status = cloud2['status'] if cloud2 else 'OFF'
    cloud2_last_updated = cloud2['last_updated'].strftime('%Y-%m-%d %H:%M:%S') if cloud2 and cloud2['last_updated'] else 'N/A'

    # --- Fetch replication log ---
    cursor.execute("""
        SELECT rl.id, rl.file_id, rl.from_cloud, rl.to_cloud, rl.status, rl.timestamp, c1.filename 
        FROM replication_log rl
        LEFT JOIN cloud1_files c1 ON rl.file_id = c1.id
        ORDER BY rl.timestamp DESC
        LIMIT 20
    """)
    replication_log = cursor.fetchall()

    # --- Analytics: Replication Rate ---
    cursor.execute("SELECT COUNT(*) AS total FROM cloud1_files")
    total_files = cursor.fetchone()['total']

    cursor.execute("SELECT COUNT(*) AS replicated FROM cloud1_files WHERE replicated=1")
    replicated_files = cursor.fetchone()['replicated']

    pending_files = total_files - replicated_files
    replication_rate = (replicated_files / total_files * 100) if total_files else 0

    db.close()

    return render_template("admin_dashboard.html",
                           cloud1_status=cloud1_status,
                           cloud1_last_updated=cloud1_last_updated,
                           cloud2_status=cloud2_status,
                           cloud2_last_updated=cloud2_last_updated,
                           replication_log=replication_log,
                           total_files=total_files,
                           replicated_files=replicated_files,
                           pending_files=pending_files,
                           replication_rate=replication_rate)




@app.route('/all_files')
def all_files():
    db, cursor = get_db_cursor()

    # Fetch files
    cursor.execute("SELECT * FROM cloud1_files ORDER BY upload_time DESC")
    cloud1_files = cursor.fetchall()
    cursor.execute("SELECT * FROM cloud2_files ORDER BY upload_time DESC")
    cloud2_files = cursor.fetchall()

    db.close()
    return render_template("all_files.html",
                           cloud1_files=cloud1_files,
                           cloud2_files=cloud2_files)

# ---------- Admin: Registered Users ----------
@app.route('/registered_users')
def registered_users():
    db, cursor = get_db_cursor()

    # Fetch all owners
    cursor.execute("SELECT id, name, email, password FROM owner ORDER BY id DESC")
    users = cursor.fetchall()

    db.close()

    return render_template("registered_users.html", users=users)

# ---------- LOGOUT ROUTES ----------

@app.route('/owner_logout')
def owner_logout():
    session.pop('owner', None)
    flash("You have been logged out!", "info")
    return redirect('/owner_login')

@app.route('/admin_logout')
def admin_logout():
    session.pop('owner', None)
    flash("You have been logged out!", "info")
    return redirect('/admin_login')


@app.route('/cloud1_logout')
def cloud1_logout():
    flash("Cloud1 logged out successfully!", "info")
    return redirect('/cloud1_login')


@app.route('/cloud2_logout')
def cloud2_logout():
    flash("Cloud2 logged out successfully!", "info")
    return redirect('/cloud2_login')

if __name__ == "__main__":
    init_db() 
    app.run(debug=True)
