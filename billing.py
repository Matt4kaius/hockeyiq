"""Stripe Checkout, customer portal, and webhook-driven entitlements."""
import hmac
import hashlib
import json
import os
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import URLError
from accounts import Problem, database, now, token

API_VERSION = '2026-11-18.endive'
LIFECYCLE = {'checkout.session.completed', 'checkout.session.async_payment_succeeded',
             'invoice.paid', 'invoice.payment_failed', 'customer.subscription.created',
             'customer.subscription.updated', 'customer.subscription.deleted',
             'customer.subscription.paused', 'customer.subscription.resumed'}
RISK = {'charge.dispute.created', 'charge.refunded', 'radar.early_fraud_warning.created'}


def settings():
    key = os.environ.get('STRIPE_RESTRICTED_KEY', '')
    price = os.environ.get('STRIPE_PRICE_ID', '')
    secret = os.environ.get('STRIPE_WEBHOOK_SECRET', '')
    if not key.startswith(('rk_test_', 'rk_live_')) or not re.fullmatch(r'price_[A-Za-z0-9]+', price) or not secret.startswith('whsec_'):
        raise Problem(503, 'Stripe is not configured for this installation.')
    return key, price, secret


def stripe_call(resource, fields=None, idem=None):
    key, _, _ = settings()
    headers = {'Authorization': 'Bearer ' + key, 'Stripe-Version': API_VERSION}
    if idem:
        headers['Idempotency-Key'] = idem
    req = Request('https://api.stripe.com/v1/' + resource, headers=headers,
                  data=urlencode(fields).encode() if fields is not None else None)
    try:
        with urlopen(req, timeout=10) as response:
            return json.load(response)
    except (URLError, TimeoutError, ValueError) as error:
        raise Problem(502, 'Stripe could not complete this request. Try again shortly.') from error


def identifier(value, prefix):
    if isinstance(value, dict):
        value = value.get('id')
    return value if isinstance(value, str) and re.fullmatch(prefix + r'_[A-Za-z0-9]+', value) else None


def checkout(path, actor, origin, portal=False):
    _, price, _ = settings()
    with database(path, True) as db:
        org = db.execute('SELECT * FROM organizations WHERE id=?', (actor['org'],)).fetchone()
        customer = org['stripe_customer']
        if portal:
            if not customer:
                raise Problem(409, 'Start a subscription before opening the Stripe portal.')
        elif not customer:
            result = stripe_call('customers', {'name':org['name'], 'email':actor['email']}, 'customer-' + org['id'])
            customer = identifier(result, 'cus')
            if not customer:
                raise Problem(502, 'Stripe did not return a customer ID.')
            db.execute('UPDATE organizations SET stripe_customer=? WHERE id=?', (customer,org['id']))
    if portal:
        return {'url':stripe_call('billing_portal/sessions', {'customer':customer,'return_url':origin+'/#organization'})['url']}
    with database(path, True) as db:
        current = stripe_call('subscriptions?' + urlencode({'customer': customer, 'status':'all','limit':100}))
        if current.get('has_more') or any(s['status'] not in ('canceled','incomplete_expired') for s in current['data']):
            raise Problem(409, 'Manage the existing subscription in the Stripe portal.')
        attempt = db.execute('SELECT * FROM billing_attempts WHERE org=?',(org['id'],)).fetchone()
        if attempt and attempt['created'] + 2200 > now():
            unique, created = attempt['token'], attempt['created']
        else:
            unique, created = token(), now()
            db.execute('INSERT OR REPLACE INTO billing_attempts VALUES(?,?,?)',(org['id'],unique,created))
    session = stripe_call('checkout/sessions',{
        'mode':'subscription','customer':customer,'client_reference_id':org['id'],
        'line_items[0][price]':price,'line_items[0][quantity]':1,
        'expires_at':created+2160, 'integration_identifier':'hockeyiq-hxwmvquj',
        'success_url':origin+'/#organization','cancel_url':origin+'/#organization'
    }, 'checkout-' + unique)
    if not session.get('url'):
        raise Problem(409, 'This Checkout session has ended. Refresh billing or open the Stripe portal.')
    return {'url':session['url']}


def signed_event(raw, header, secret):
    fields = [s.strip().partition('=') for s in header.split(',')]
    timestamps = [v for k, _, v in fields if k == 't']
    if len(timestamps) != 1 or not timestamps[0].isdigit() or abs(now()-int(timestamps[0]))>300:
        raise Problem(400, 'Invalid Stripe signature.')
    mac = hmac.new(secret.encode(), timestamps[0].encode()+b'.'+raw, hashlib.sha256).hexdigest()
    if not any(k=='v1' and len(v)==64 and v.isascii() and hmac.compare_digest(mac,v) for k,_,v in fields):
        raise Problem(400, 'Invalid Stripe signature.')
    return json.loads(raw)


def route_event(kind, obj):
    if kind in RISK:
        charge = obj if kind=='charge.refunded' else stripe_call('charges/' + identifier(obj['charge'],'ch'))
        return identifier(charge.get('customer'),'cus'), None
    customer = identifier(obj.get('customer'),'cus')
    if kind.startswith('invoice.'):
        detail = (obj.get('parent') or {}).get('subscription_details') or {}
        sub = identifier(detail.get('subscription') or obj.get('subscription'),'sub')
    elif kind.startswith('customer.subscription.'):
        sub = identifier(obj,'sub')
    else:
        sub = identifier(obj.get('subscription'),'sub')
    return customer, sub


def verified_through(subscription, customer, price):
    if identifier(subscription.get('customer'),'cus') != customer or subscription['status'] != 'active' or subscription.get('pause_collection'):
        return 0
    matching = [x['current_period_end'] for x in subscription['items']['data'] if x['price']['id'] == price]
    invoice = subscription.get('latest_invoice') or {}
    if not matching or invoice.get('status') != 'paid' or invoice.get('amount_paid',0) <= 0:
        return 0
    payments = (invoice.get('payments') or {}).get('data',[])
    succeeded = any(p.get('status') == 'paid' and p.get('amount_paid',0)>0 and
                    (p.get('payment') or {}).get('type') in ('payment_intent','charge') for p in payments)
    return min(matching) if succeeded else 0


def webhook(path, raw, header):
    key, price, secret = settings()
    event = signed_event(raw, header, secret)
    if event.get('livemode') != key.startswith('rk_live_'):
        raise Problem(400, 'Stripe mode does not match.')
    kind = event['type']
    if kind not in LIFECYCLE | RISK:
        return {'received': True}
    with database(path, True) as db:
        if db.execute('SELECT 1 FROM stripe_events WHERE id=?',(event['id'],)).fetchone():
            return {'received': True}
        customer, sub = route_event(kind,event['data']['object'])
        org = db.execute('SELECT * FROM organizations WHERE stripe_customer=?',(customer,)).fetchone()
        if org and kind in RISK:
            db.execute('UPDATE organizations SET risk_hold=1 WHERE id=?',(org['id'],))
        elif org and sub:
            subscription = stripe_call('subscriptions/' + sub + '?' + urlencode({'expand[]':'latest_invoice.payments'}))
            expiry = verified_through(subscription,customer,price)
            if not org['stripe_subscription'] or org['stripe_subscription'] == sub or (expiry > now() and org['paid_until'] <= now()):
                db.execute('UPDATE organizations SET stripe_subscription=?,paid=?,paid_until=? WHERE id=?',
                           (sub, int(expiry > now()), expiry, org['id']))
        db.execute('INSERT INTO stripe_events VALUES(?,?)',(event['id'],now()))
    return {'received': True}
