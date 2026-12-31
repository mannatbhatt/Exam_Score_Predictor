import getpass, secrets
import app

email = input("Account email: ").strip().lower()
if not app.query("SELECT 1 FROM users WHERE email=?", (email,)):
    raise SystemExit("No account uses that email.")
password = getpass.getpass("New password (8+ characters): ")
if len(password) < 8:
    raise SystemExit("Password too short.")
salt = secrets.token_bytes(16)
app.query("UPDATE users SET salt=?, password=? WHERE email=?", (salt, app.hashed(password, salt), email))
app.query("DELETE FROM tokens WHERE email=?", (email,))
print("Password changed.")
