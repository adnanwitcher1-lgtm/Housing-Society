# EstatePulse

Housing society ERP with an AI-powered CRM (Django). Includes plots, bookings, installments, payments, transfers, complaints, a customer portal, and a WhatsApp lead bot powered by Gemini.

## Setup
```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

## Environment variables
Create a `.env` file in the project root with:
```
GEMINI_API_KEY=
WHATSAPP_TOKEN=
WHATSAPP_PHONE_NUMBER_ID=
WHATSAPP_BUSINESS_ACCOUNT_ID=
WHATSAPP_VERIFY_TOKEN=
```

## WhatsApp webhook
Run `ngrok http 8000`, then set the Meta callback URL to
`https://<your-ngrok-domain>/webhooks/whatsapp/` using the verify token from `.env`.