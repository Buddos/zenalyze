#!/usr/bin/env python3
"""
Diagnostic utility to check Supabase configuration and PostgreSQL database connection.
"""
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / '.env')

def check_supabase():
    print("=" * 60)
    print("      Zenalyze -> Supabase Connection Diagnostic")
    print("=" * 60)
    
    supabase_url = os.environ.get('SUPABASE_URL')
    supabase_key = os.environ.get('SUPABASE_ANON_KEY')
    database_url = os.environ.get('DATABASE_URL', '').strip()
    db_password = os.environ.get('SUPABASE_DB_PASSWORD')
    db_host = os.environ.get('SUPABASE_DB_HOST')
    db_user = os.environ.get('SUPABASE_DB_USER')

    try:
        database_url_scheme = urlsplit(database_url).scheme.lower() if database_url else ''
    except ValueError:
        database_url_scheme = ''
    postgres_url_configured = database_url_scheme in {'postgres', 'postgresql'}
    split_connection_configured = bool(db_host and db_user and db_password)

    print(f"[*] Supabase project URL:{' Configured' if supabase_url else ' Missing'}")
    print(f"[*] Anon/Publishable Key:{' Present' if supabase_key else ' Missing'}")
    print(f"[*] PostgreSQL URI:      {' Configured' if postgres_url_configured else ' Missing or invalid'}")
    print(f"[*] Split DB settings:   {' Complete' if split_connection_configured else ' Incomplete'}")
    print("-" * 60)
    
    # 1. Test Supabase REST Reachability
    if supabase_url:
        try:
            import requests
            print("[+] Testing Supabase REST Endpoint reachability...")
            res = requests.get(f"{supabase_url}/rest/v1/", headers={
                'apikey': supabase_key or '',
                'Authorization': f"Bearer {supabase_key or ''}"
            }, timeout=5)
            # Status 200 or 401 (Secret API key required) means the Supabase project is active and responding
            if res.status_code in [200, 401]:
                print(f"    -> Supabase API is REACHABLE and ACTIVE (HTTP status: {res.status_code})")
            else:
                print(f"    -> Supabase returned HTTP status: {res.status_code}")
        except Exception as error:
            print(f"    [!] Supabase REST request failed ({type(error).__name__}).")

    # 2. Test PostgreSQL Database Connection
    print("\n[+] Testing Django PostgreSQL Database Connection...")
    if not postgres_url_configured and not split_connection_configured:
        if not database_url and not db_password:
            print("    [-] Django is currently using the local SQLite fallback: BASE_DIR / 'db.sqlite3'.")
        elif database_url_scheme in {'http', 'https'}:
            print("    [-] DATABASE_URL is an HTTPS API endpoint, not a PostgreSQL connection URI.")
        else:
            print("    [-] PostgreSQL connection settings are incomplete.")
        print("\n--> TO CONNECT TO SUPABASE POSTGRESQL:")
        print("    1. Open the active project in your Supabase Dashboard.")
        print("    2. Open Connect and copy its Transaction Pooler connection string (port 6543).")
        print("    3. Paste it into your .env file as:")
        print("       DATABASE_URL=<complete-connection-string-from-Supabase>")
        print("       Include sslmode=require and use the pooler host and username from that project.")
        return

    try:
        import django
        os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'zenalyze_project.settings')
        django.setup()
        from django.db import connection
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1;")
            cursor.fetchone()
        if connection.vendor != 'postgresql':
            print(f"    [!] Connected to {connection.vendor}, not PostgreSQL.")
        else:
            print("    -> SUCCESS! Django connected to Supabase PostgreSQL.")
    except Exception as error:
        print(f"    [!] Database connection failed ({type(error).__name__}).")
        print("    Verify the PostgreSQL URI or split settings in the Supabase Connect dialog.")

if __name__ == '__main__':
    check_supabase()
