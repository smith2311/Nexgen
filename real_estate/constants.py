"""Choice lists for the Real Estate module.

Held here rather than on the models so the forms, the Excel importers and the
downloadable templates all validate against one list. An importer that accepted
a currency the form rejects would let bad data in through the back door.
"""

# ── Real Estate Master ──────────────────────────────────────────────────────

PROPERTY_TYPES = ['Office', 'Office + WH', 'Own', 'Own WH', 'WH']

UNITS = ['Sqm', 'Sqft', 'Offices', 'Acres', 'Hectares']

PAYMENT_METHODS = [
    'Auto-Debit',
    'Manual Transfer / Bank Transfer',
    'Cheque',
    'Cash',
    'Not Applicable',
]

# ── Payment Tracker ─────────────────────────────────────────────────────────

# 'Overdue' is deliberately NOT here. It is derived from Pending + a due date in
# the past (see RealEstatePayment.status_bucket), so it cannot be selected and
# cannot go stale. A stored Overdue would start lying the day after it was set.
PAYMENT_STATUSES = ['Paid', 'Pending', 'Partially Paid']

STATUS_PAID = 'Paid'
STATUS_PENDING = 'Pending'
STATUS_PARTIAL = 'Partially Paid'

# The four mutually exclusive buckets the dashboard reports on. Pending and
# Overdue split the stored 'Pending' status by due date, so the four always sum
# to the invoice count — which is what makes the payment panels reconcile.
BUCKET_PAID = 'paid'
BUCKET_PENDING = 'pending'
BUCKET_OVERDUE = 'overdue'
BUCKET_PARTIAL = 'partially_paid'

BUCKETS = [
    {'key': BUCKET_PAID,    'label': 'Paid',           'tone': 'green'},
    {'key': BUCKET_PENDING, 'label': 'Pending',        'tone': 'amber'},
    {'key': BUCKET_OVERDUE, 'label': 'Overdue',        'tone': 'red'},
    {'key': BUCKET_PARTIAL, 'label': 'Partially Paid', 'tone': 'blue'},
]

# Free text that means "there is no separate figure — it is already in the rent".
# Stored verbatim for display and treated as zero in every sum.
INCLUDED_TOKENS = {'included', 'incl', 'incl.', 'inclusive', 'included in rent'}

# ── Shared ──────────────────────────────────────────────────────────────────

# ISO 4217. The spec names eleven explicitly and ends with "etc."; the rest are
# the currencies Meril's existing subsidiaries actually bill in.
CURRENCIES = [
    'EUR', 'USD', 'CAD', 'INR', 'GBP', 'ZAR', 'BRL', 'PLN', 'RUB', 'VND', 'MYR',
    'AED', 'AUD', 'BDT', 'CHF', 'CNY', 'COP', 'CZK', 'DKK', 'EGP', 'HKD', 'HUF',
    'IDR', 'JPY', 'KES', 'KRW', 'LKR', 'MAD', 'MXN', 'NGN', 'NOK', 'NPR', 'NZD',
    'PHP', 'PKR', 'RON', 'SAR', 'SEK', 'SGD', 'THB', 'TRY', 'TWD', 'UAH', 'VES',
]

COUNTRIES = [
    'Argentina', 'Australia', 'Austria', 'Bangladesh', 'Belgium', 'Brazil',
    'Bulgaria', 'Canada', 'Chile', 'China', 'Colombia', 'Croatia', 'Czechia',
    'Denmark', 'Ecuador', 'Egypt', 'Finland', 'France', 'Germany', 'Ghana',
    'Greece', 'Hong Kong', 'Hungary', 'India', 'Indonesia', 'Ireland', 'Israel',
    'Italy', 'Japan', 'Jordan', 'Kazakhstan', 'Kenya', 'Kuwait', 'Malaysia',
    'Mexico', 'Morocco', 'Nepal', 'Netherlands', 'New Zealand', 'Nigeria',
    'Norway', 'Oman', 'Pakistan', 'Peru', 'Philippines', 'Poland', 'Portugal',
    'Qatar', 'Romania', 'Russia', 'Saudi Arabia', 'Serbia', 'Singapore',
    'Slovakia', 'Slovenia', 'South Africa', 'South Korea', 'Spain', 'Sri Lanka',
    'Sweden', 'Switzerland', 'Taiwan', 'Tanzania', 'Thailand', 'Tunisia',
    'Turkey', 'UAE', 'Uganda', 'Ukraine', 'United Kingdom', 'United States',
    'Uruguay', 'Uzbekistan', 'Venezuela', 'Vietnam', 'Zambia', 'Zimbabwe',
]


def as_choices(values):
    """Django choices from a flat list — value and label are the same string."""
    return [(v, v) for v in values]


# ── Lease expiry buckets ────────────────────────────────────────────────────
#
# (key, label, management view, action, lower bound, upper bound) in days from
# today. Bounds are inclusive; None means unbounded on that side. The dashboard
# renders all five rows even when a bucket is empty — a missing "Expired" row
# reads as "none expired", which is a different claim from "not shown".
LEASE_BUCKETS = [
    ('expired',  'Expired',      'Immediate', 'Renew / exit', None, -1),
    ('d90',      '≤ 90 days',    'High',      'Start action', 0,    90),
    ('d180',     '91–180 days',  'Medium',    'Plan',         91,   180),
    ('d365',     '181–365 days', 'Watch',     'Monitor',      181,  365),
    ('beyond',   '> 365 days',   'Stable',    'Monitor',      366,  None),
]

# Priority badge for the action list, keyed off the same day counts so a row's
# badge can never disagree with the bucket it was counted into.
PRIORITIES = [
    ('Expired', 'red',    None, -1),
    ('High',    'orange', 0,    90),
    ('Medium',  'yellow', 91,   180),
    ('Watch',   'blue',   181,  365),
    ('Stable',  'green',  366,  None),
]


def priority_for(days_left):
    """(label, tone) for a day count. None when there is no lease end date."""
    if days_left is None:
        return (None, 'muted')
    for label, tone, lo, hi in PRIORITIES:
        if (lo is None or days_left >= lo) and (hi is None or days_left <= hi):
            return (label, tone)
    return (None, 'muted')
