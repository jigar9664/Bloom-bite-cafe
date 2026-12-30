# Bloom & Bite Café — Disaster Recovery & Cross-Machine Restore Guide (`RECOVERY.md`)

This guide explains how to recover the complete Bloom & Bite Café application and MySQL database on another **macOS** or **Windows** computer.

---

## 1. Securely Backing Up `.env` & Database Dumps (Never Commit to GitHub)
- `.env`, `backups/`, `*.sql`, and `*.tar.gz` are excluded by `.gitignore`.
- **How to back up `.env` securely:**
  - Store `.env` inside an encrypted password manager (1Password / Bitwarden Secure Note), an encrypted disk image (macOS APFS Encrypted DMG / Windows BitLocker USB), or `gpg -c .env`.
  - **Never** send `.env` or `.sql` dumps over unencrypted email, chat, or public cloud links, and **never** commit them to Git.
- **How to create a fresh local backup:**
  ```bash
  # 1. Code archive (excluding .env, venv, db.sqlite3)
  tar --exclude='bloom_bite_project/.env' --exclude='bloom_bite_project/.venv' \
      --exclude='*/__pycache__' --exclude='bloom_bite_project/db.sqlite3' \
      -czf bloom_bite_project_$(date +%F).tar.gz bloom_bite_project

  # 2. Consistent MySQL dump
  mysqldump -u bloom_bite_app -p --lock-tables=false --no-tablespaces \
      --set-gtid-purged=OFF --routines --triggers bloom_bite > bloom_bite_db_$(date +%F).sql
  ```

---

## 2. Step-by-Step Recovery on Another Mac or Windows Computer

### Step 1: Restore Project Files
- **Option A (From GitHub):**
  ```bash
  git clone -b development https://github.com/jigar9664/Bloom-bite-cafe.git
  cd Bloom-bite-cafe
  ```
- **Option B (From Backup Archive):**
  - Extract `bloom_bite_project_YYYY-MM-DD.tar.gz` into your project folder.

### Step 2: Recreate Python Virtual Environment & Install Dependencies
- **macOS:**
  ```bash
  python3 -m venv .venv
  source .venv/bin/activate
  pip install --upgrade pip
  pip install -r bloom_bite_project/requirements.txt
  ```
- **Windows (PowerShell):**
  ```powershell
  python -m venv .venv
  .\.venv\Scripts\Activate.ps1
  python -m pip install --upgrade pip
  pip install -r bloom_bite_project\requirements.txt
  ```
  *(Note: On Windows, if `mysqlclient` wheel installation fails, install MySQL Connector/C or Visual C++ Build Tools.)*

### Step 3: Create Target MySQL Database & App User
```sql
CREATE DATABASE IF NOT EXISTS bloom_bite CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'bloom_bite_app'@'localhost' IDENTIFIED BY 'YOUR_STRONG_PASSWORD';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, REFERENCES, DROP
  ON bloom_bite.* TO 'bloom_bite_app'@'localhost';
GRANT ALL PRIVILEGES ON test_bloom_bite.* TO 'bloom_bite_app'@'localhost';
FLUSH PRIVILEGES;
```

### Step 4: Restore the MySQL Backup
- **macOS / Linux:**
  ```bash
  mysql -u bloom_bite_app -p bloom_bite < bloom_bite_db_YYYY-MM-DD.sql
  ```
- **Windows (PowerShell):**
  ```powershell
  Get-Content bloom_bite_db_YYYY-MM-DD.sql | mysql -u bloom_bite_app -p bloom_bite
  ```

### Step 5: Restore `.env` Privately
Place your securely backed-up `.env` into `bloom_bite_project/.env` (or recreate it from `.env.example` with your `DJANGO_SECRET_KEY`, `DB_PASSWORD`, and Razorpay Test Mode keys).

### Step 6: Verify Integrity & Start Localhost
```bash
cd bloom_bite_project
python manage.py check
python manage.py migrate --check
python manage.py test cafe -v 2
python manage.py runserver 127.0.0.1:8000
```
Verify http://127.0.0.1:8000/api/v1/health/ returns `{"status": "ok"}`, http://127.0.0.1:8000/menu/ displays all 30 items, and http://127.0.0.1:8000/portal/login/ opens the Admin Portal.
