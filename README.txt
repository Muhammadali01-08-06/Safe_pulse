SafePulse - chalane ke steps (Windows, VS Code)

1. VS Code mein File > Open Folder se SEEDHA "safepulse_backend" folder kholein.
2. Terminal kholein (Ctrl + ~) aur ek ek line chalayein:
     python -m venv venv
     venv\Scripts\activate
     pip install -r requirements.txt
     uvicorn main:app --reload
   (Agar activate par error aaye: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned)
3. Browser mein kholein:
     http://127.0.0.1:8000/ui/home_protection_dashboard/code.html
     http://127.0.0.1:8000/docs   (API test)

Optional (real SMS ke liye, server chalane se pehle):
     $env:TWILIO_SID="ACxxxx"
     $env:TWILIO_TOKEN="xxxx"
     $env:TWILIO_FROM="+1xxxxxxxxxx"
     $env:POLICE_PHONE="+92..."
     $env:MEDICAL_PHONE="+92..."

Live location:
     Live Map screen par "Share live link" button link copy karta hai (/track/<alert id>).
     Doosre log tab dekh sakte hain jab server public ho (ngrok), phir pehle ye set karein:
     $env:TRACK_BASE_URL="https://aap-ka-ngrok-link"
