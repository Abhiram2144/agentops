"""
Seed the database with demo orders and KB articles.

Usage:
    python scripts/seed_db.py

Optionally set OPENAI_API_KEY in your .env to also generate and store
embeddings for KB articles (enables semantic search).
"""
import asyncio
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import text

from app.db.models import Base, KBArticle, Order
from app.db.session import AsyncSessionLocal, engine


ORDERS = [
    {
        "order_number": "123",
        "customer_email": "alice@example.com",
        "status": "shipped",
        "carrier": "DHL",
        "tracking_number": "DHL9876543",
        "items": [{"name": "Wireless Headphones", "qty": 1, "price": 89.99}],
        "total_amount": 89.99,
        "placed_at": datetime(2026, 11, 10, 14, 30, tzinfo=timezone.utc),
        "eta": "2026-11-22",
        "delivered_at": None,
        "notes": None,
    },
    {
        "order_number": "456",
        "customer_email": "bob@example.com",
        "status": "processing",
        "carrier": None,
        "tracking_number": None,
        "items": [{"name": "Blue T-shirt", "qty": 1, "price": 29.99}, {"name": "Black Jeans", "qty": 1, "price": 59.99}],
        "total_amount": 89.98,
        "placed_at": datetime(2026, 11, 18, 9, 15, tzinfo=timezone.utc),
        "eta": "2026-11-25",
        "delivered_at": None,
        "notes": "Gift wrapping requested",
    },
    {
        "order_number": "789",
        "customer_email": "carol@example.com",
        "status": "delivered",
        "carrier": "FedEx",
        "tracking_number": "FX123456789",
        "items": [{"name": "Laptop Stand", "qty": 1, "price": 45.00}],
        "total_amount": 45.00,
        "placed_at": datetime(2026, 11, 10, 11, 0, tzinfo=timezone.utc),
        "eta": "2026-11-15",
        "delivered_at": datetime(2026, 11, 15, 16, 20, tzinfo=timezone.utc),
        "notes": None,
    },
    {
        "order_number": "321",
        "customer_email": "dave@example.com",
        "status": "cancelled",
        "carrier": None,
        "tracking_number": None,
        "items": [{"name": "Coffee Maker", "qty": 1, "price": 149.99}],
        "total_amount": 149.99,
        "placed_at": datetime(2026, 11, 5, 8, 0, tzinfo=timezone.utc),
        "eta": None,
        "delivered_at": None,
        "notes": "Cancelled by customer — full refund issued 2026-11-06",
    },
    {
        "order_number": "654",
        "customer_email": "eve@example.com",
        "status": "returned",
        "carrier": "UPS",
        "tracking_number": "UPS987654321",
        "items": [{"name": "Running Shoes", "qty": 1, "price": 110.00}],
        "total_amount": 110.00,
        "placed_at": datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc),
        "eta": "2026-11-08",
        "delivered_at": datetime(2026, 11, 8, 14, 0, tzinfo=timezone.utc),
        "notes": "Return initiated — wrong size. Refund pending.",
    },
    {
        "order_number": "987",
        "customer_email": "frank@example.com",
        "status": "shipped",
        "carrier": "USPS",
        "tracking_number": "9400111899223456789012",
        "items": [
            {"name": "USB-C Hub", "qty": 1, "price": 39.99},
            {"name": "HDMI Cable 2m", "qty": 2, "price": 12.99},
        ],
        "total_amount": 65.97,
        "placed_at": datetime(2026, 11, 16, 7, 45, tzinfo=timezone.utc),
        "eta": "2026-11-23",
        "delivered_at": None,
        "notes": None,
    },
    {
        "order_number": "111",
        "customer_email": "grace@example.com",
        "status": "processing",
        "carrier": None,
        "tracking_number": None,
        "items": [{"name": "Smart Watch", "qty": 1, "price": 299.00}],
        "total_amount": 299.00,
        "placed_at": datetime(2026, 11, 19, 20, 0, tzinfo=timezone.utc),
        "eta": "2026-11-26",
        "delivered_at": None,
        "notes": "Express shipping selected",
    },
    {
        "order_number": "222",
        "customer_email": "henry@example.com",
        "status": "delivered",
        "carrier": "DHL",
        "tracking_number": "DHL1122334455",
        "items": [{"name": "Mechanical Keyboard", "qty": 1, "price": 180.00}],
        "total_amount": 180.00,
        "placed_at": datetime(2026, 11, 8, 13, 0, tzinfo=timezone.utc),
        "eta": "2026-11-14",
        "delivered_at": datetime(2026, 11, 13, 10, 30, tzinfo=timezone.utc),
        "notes": None,
    },
]


KB_ARTICLES = [
    # Shipping
    {
        "category": "shipping",
        "title": "Shipping Times & Carriers",
        "content": "Standard delivery takes 3-5 business days. Express delivery takes 1-2 business days. We ship via DHL, FedEx, USPS, and UPS depending on your location. Orders placed before 2 PM on business days are dispatched the same day. Weekend orders are processed the following Monday.",
    },
    {
        "category": "shipping",
        "title": "Package Not Arrived",
        "content": "If your package has not arrived by the estimated delivery date, first check the tracking number provided in your dispatch email. Allow an extra 2 business days during peak periods. If the tracking shows no movement for 5+ days, contact support with your order number and we will investigate with the carrier and issue a replacement or refund if necessary.",
    },
    {
        "category": "shipping",
        "title": "Lost or Stolen Packages",
        "content": "If your tracking shows 'delivered' but you did not receive the package, check with neighbours and around your property first. If still missing, report it within 7 days of the delivery date. We will file a carrier claim and either resend the order or issue a full refund. Claims take 5-10 business days to process.",
    },
    {
        "category": "shipping",
        "title": "International Shipping",
        "content": "We ship internationally to 45+ countries. International delivery takes 7-14 business days. Customs duties and taxes are the responsibility of the recipient. Tracking is available for all international orders. Some remote regions may have additional delays.",
    },
    # Returns
    {
        "category": "returns",
        "title": "Return Policy",
        "content": "Items can be returned within 30 days of delivery for a full refund, provided they are in original unused condition with packaging intact. Digital products and personalised items are non-refundable. To initiate a return, contact support with your order number and reason for return. We will email a prepaid return label within 24 hours.",
    },
    {
        "category": "returns",
        "title": "Damaged or Defective Items",
        "content": "If you received a damaged or defective item, please contact us within 7 days of delivery with photos of the damage. We will arrange a free replacement or full refund at your preference. You do not need to return the damaged item in most cases. Refunds for damaged items are processed within 3-5 business days.",
    },
    {
        "category": "returns",
        "title": "Refund Processing Times",
        "content": "Once we receive and inspect your return, refunds are processed within 2-3 business days. The refund will be credited back to your original payment method. Bank processing times may add an additional 3-5 business days before the amount appears in your account. You will receive an email confirmation when the refund is issued.",
    },
    {
        "category": "returns",
        "title": "Exchange Policy",
        "content": "We offer free exchanges for size or colour variations within 30 days of delivery. Contact support with your order number and the item you want instead. We will send the replacement before receiving your return, subject to stock availability. You have 14 days to send back the original item.",
    },
    # Billing
    {
        "category": "billing",
        "title": "Billing FAQ",
        "content": "Charges appear on your statement within 24-48 hours of placing an order. The charge will show as AGENTOPS or AGENTOPS.DEV on your statement. If you see an unexpected charge, contact us immediately with the amount and date. We can verify any charge and issue a refund for unauthorised transactions within 24 hours.",
    },
    {
        "category": "billing",
        "title": "Duplicate Charges",
        "content": "Duplicate charges occasionally occur due to payment processing errors. If you see two identical charges for the same order, contact us with your order number and both charge details. We will verify the duplicate and refund it within 1-2 business days. We recommend also alerting your bank to the duplicate charge.",
    },
    {
        "category": "billing",
        "title": "Subscription & Auto-Renewal",
        "content": "Subscriptions renew automatically on the same day each month. You will receive a reminder email 7 days before renewal. To cancel, go to Account > Subscriptions > Cancel before the renewal date. Cancellations take effect at the end of the current billing period. Refunds for accidental renewals are available if requested within 48 hours.",
    },
    {
        "category": "billing",
        "title": "Payment Methods",
        "content": "We accept Visa, Mastercard, American Express, PayPal, Apple Pay, and Google Pay. All transactions are encrypted using TLS 1.3. We do not store full card numbers. If a payment fails, try a different card or contact your bank. Buy-now-pay-later options are available at checkout via Klarna.",
    },
    # Technical
    {
        "category": "technical",
        "title": "Login & Account Access Problems",
        "content": "If you cannot log in, first try resetting your password via the 'Forgot Password' link. The reset email arrives within 2 minutes — check your spam folder. If you still cannot access your account after a password reset, contact support with your registered email address. We can verify your identity and restore access within 1 hour.",
    },
    {
        "category": "technical",
        "title": "Account Security & Compromised Accounts",
        "content": "If you believe your account has been compromised — unexpected password changes, unrecognised orders, or suspicious login emails — contact support immediately. We will freeze the account, investigate recent activity, and secure it. Change your password on any other sites where you used the same credentials. We treat all account compromise reports as critical priority.",
    },
    {
        "category": "technical",
        "title": "App & Website Errors",
        "content": "If you experience errors on our website or app, try clearing your browser cache and cookies, then reload. For app issues, try force-closing and reopening, or uninstalling and reinstalling. If the problem persists, note the error message, the page/screen where it occurred, your device and browser/app version, and contact support with these details.",
    },
    # General
    {
        "category": "general",
        "title": "Contact Support",
        "content": "Our support team is available Monday to Friday 9 AM – 6 PM EST, and Saturday 10 AM – 4 PM EST. Response times: live chat under 2 minutes, email within 4 hours on business days. For urgent issues (fraud, account compromise, lost high-value orders) use the 'Urgent' flag when submitting a ticket.",
    },
    {
        "category": "general",
        "title": "Order Cancellation",
        "content": "Orders can be cancelled free of charge within 1 hour of placement, before they enter processing. After that, cancellation is not guaranteed as the item may already be packed. If the order cannot be cancelled, you can return it for a full refund once delivered. Contact support as early as possible to maximise the chance of cancellation.",
    },
]


async def seed() -> None:
    async with engine.begin() as conn:
        # Ensure tables exist (safe — skips tables that already exist)
        await conn.run_sync(Base.metadata.create_all)

        # Enable pgvector extension if available (non-fatal if not installed)
        try:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        except Exception:
            pass

    async with AsyncSessionLocal() as db:
        # ── Orders ───────────────────────────────────────────────
        existing = (await db.execute(text("SELECT order_number FROM orders"))).scalars().all()
        existing_set = set(existing)
        inserted_orders = 0
        for o in ORDERS:
            if o["order_number"] not in existing_set:
                db.add(Order(**o))
                inserted_orders += 1
        await db.commit()
        print(f"Orders: {inserted_orders} inserted, {len(ORDERS) - inserted_orders} already existed")

        # ── KB Articles ───────────────────────────────────────────
        existing_kb = (await db.execute(text("SELECT title FROM kb_articles"))).scalars().all()
        existing_kb_set = set(existing_kb)
        inserted_kb = 0
        for a in KB_ARTICLES:
            if a["title"] not in existing_kb_set:
                db.add(KBArticle(**a, embedding=None))
                inserted_kb += 1
        await db.commit()
        print(f"KB Articles: {inserted_kb} inserted, {len(KB_ARTICLES) - inserted_kb} already existed")

        # ── Embeddings (optional — requires OPENAI_API_KEY) ───────
        from app.core.config import settings
        api_key = settings.openai_api_key or os.getenv("OPENAI_API_KEY")
        if not api_key:
            print("openai_api_key not found in .env or environment — skipping embedding generation (keyword search will be used)")
            return

        try:
            from openai import AsyncOpenAI
            client = AsyncOpenAI(api_key=api_key)

            articles_without_embeddings = (
                await db.execute(text("SELECT id, content FROM kb_articles WHERE embedding IS NULL"))
            ).fetchall()

            if not articles_without_embeddings:
                print("All KB articles already have embeddings")
                return

            print(f"Generating embeddings for {len(articles_without_embeddings)} articles…")
            for row in articles_without_embeddings:
                resp = await client.embeddings.create(model="text-embedding-3-small", input=row[1])
                embedding = resp.data[0].embedding
                await db.execute(
                    text("UPDATE kb_articles SET embedding = CAST(:emb AS vector) WHERE id = :id"),
                    {"emb": str(embedding), "id": row[0]},
                )
            await db.commit()
            print(f"Embeddings generated for {len(articles_without_embeddings)} articles — semantic search enabled")
        except Exception as exc:
            print(f"Embedding generation failed: {exc}")


if __name__ == "__main__":
    asyncio.run(seed())
