import os
import time
import datetime
from datetime import timedelta
import subprocess
import requests
from email.utils import parsedate_to_datetime
import win32com.client
from google.cloud import storage
import google.auth._helpers
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Absolute original clocks to prevent the time-travel bug
TRUE_ORIGINAL_UTC_NOW = google.auth._helpers.utcnow
TRUE_ORIGINAL_TIME = time.time

POWER_AUTOMATE_URL = os.getenv("POWER_AUTOMATE_URL")

def calibrate_time():
    """Fetches real-world time to keep GCP authentication happy."""
    try:
        response = requests.head("https://www.google.com")
        google_time = parsedate_to_datetime(response.headers['Date']).replace(tzinfo=None)
        local_time = datetime.datetime.utcnow()
        time_offset = google_time - local_time
        
        def synced_utcnow(): return TRUE_ORIGINAL_UTC_NOW() + time_offset
        google.auth._helpers.utcnow = synced_utcnow
        
        def synced_time(): return TRUE_ORIGINAL_TIME() + time_offset.total_seconds()
        time.time = synced_time
    except Exception as e:
        print(f"Calibration warning: {e}")

def fetch_credentials_from_cloud():
    response = requests.post(POWER_AUTOMATE_URL, json={}, timeout=30)
    if response.status_code == 200:
        creds = response.json()
        return creds.get("username"), creds.get("password")
    raise ConnectionError("Failed to fetch cloud credentials.")

def open_sap_and_login(username, password):
    sap_path = r"C:\Program Files (x86)\SAP\FrontEnd\SAPgui\saplogon.exe"
    subprocess.Popen(sap_path)
    time.sleep(15)
    
    sap_gui_auto = win32com.client.GetObject("SAPGUI")
    application = sap_gui_auto.GetScriptingEngine
    connection = application.OpenConnection("1. JSW ECC PRODUCTION", True)
    time.sleep(3)
    session = connection.Children(0)
    
    # Login logic
    session.findById("wnd[0]/usr/txtRSYST-BNAME").text = username
    session.findById("wnd[0]/usr/pwdRSYST-BCODE").text = password
    session.findById("wnd[0]").sendVKey(0)
    time.sleep(2)
    return session

def run_sodet_pipeline():
    try:
        calibrate_time()
        username, password = fetch_credentials_from_cloud()
        session = open_sap_and_login(username, password)
        
        # Enter Transaction
        session.findById("wnd[0]/tbar[0]/okcd").text = "/nZSD_SODET"
        session.findById("wnd[0]").sendVKey(0)
        time.sleep(2)

        # Fill Fields
        today = datetime.datetime.now()
        month_start = today.replace(day=1).strftime("%d.%m.%Y")
        month_end = (today.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        
        session.findById("wnd[0]/usr/ctxtS_FKDAT-LOW").text = month_start
        session.findById("wnd[0]/usr/ctxtS_FKDAT-HIGH").text = month_end.strftime("%d.%m.%Y")
        session.findById("wnd[0]/usr/ctxtS_WERKS-LOW").text = "1007"
        
        # Payer Selection
        session.findById("wnd[0]/usr/btn%_S_KUNNR_%_APP_%-VALU_PUSH").press()
        time.sleep(1)
        session.findById("wnd[1]/usr/tabsTAB_STRIP/tabpSIVA/ssubSCREEN_HEADER:SAPLALDB:3010/tblSAPLALDBSINGLE/ctxtRSCSEL_255-SLOW_I[1,0]").text = "40102336"
        session.findById("wnd[1]/usr/tabsTAB_STRIP/tabpSIVA/ssubSCREEN_HEADER:SAPLALDB:3010/tblSAPLALDBSINGLE/ctxtRSCSEL_255-SLOW_I[1,1]").text = "40101601"
        session.findById("wnd[1]/tbar[0]/btn[8]").press()
        
        session.findById("wnd[0]/usr/radP_ALL").select()
        session.findById("wnd[0]/usr/chkP_SOCHAR").selected = True
        session.findById("wnd[0]/tbar[1]/btn[8]").press()
        
        print("Waiting 10 minutes for report load...")
        time.sleep(600)
        
        # Select Layout
        session.findById("wnd[0]/tbar[1]/btn[33]").press()
        time.sleep(2)
        # Assuming Rakeshbhai is index 10; adjust if needed based on your SAP list order
        session.findById("wnd[1]/usr/cntlGRID1/shellcont/shell").setCurrentCell(10, "LAYOUT")
        session.findById("wnd[1]/tbar[0]/btn[2]").press()
        
        # Export
        session.findById("wnd[0]/mbar/menu[0]/menu[3]/menu[1]").select()
        time.sleep(3)
        session.findById("wnd[1]/usr/ctxtDY_PATH").text = "C:\\TEMP\\"
        session.findById("wnd[1]/usr/ctxtDY_FILENAME").text = "SODET_EXPORT.XLSX"
        session.findById("wnd[1]/tbar[0]/btn[11]").press()
        
        print("Success: Report exported.")

    except Exception as e:
        print(f"Pipeline failed: {e}")
    finally:
        os.system("taskkill /F /IM saplogon.exe >nul 2>&1")

if __name__ == "__main__":
    run_sodet_pipeline()