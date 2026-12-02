"""What the portfolio dashboard may filter, group and draw.

The page is the Global Service Procurement dashboard (gsp_dashboard.js and
_dashboard_body.html), fed from the RealEstateHandler.ashx register instead of a
purchase sheet. These lists are what that script reads from the page, and
what the panel endpoint validates against, in the same shape as
global_service_procurement/columns.py.

``field`` is a key of services.portfolio_source.normalise(). The dimension list
is closed on purpose: the panel endpoint resolves a name against it and refuses
anything else.

Country, State and Division come from the handler as ids ("101", "22", "2").
``lookup`` names the master that turns an id into a name (CountriesHandler.ashx,
StateMaster1Handler.ashx, and CompaniesHandler.ashx, since a division is a company);
``name_only`` tells gsp_dashboard.js and the filter popup to show that name
while the id stays what is filtered on. An id the master does not know shows
as itself. City has no master yet, so it stays an id.

A filter and a dimension that share a name are what let a clicked bar become a
page filter, so every filter here has a dimension of the same name.
"""
from global_service_procurement.columns import CHART_TYPES, PANEL_LIMITS

NOT_SET = 'Not set'

# ``parent`` on a filter narrows its values to those whose master record
# belongs to what is picked in the parent filter (a State's countryId from
# StateMaster1Handler.ashx). With no master link, the register rows decide: a
# Country sits under the Region its rows carry (India, or Subsidiaries for
# every other country). See services.portfolio.filter_options.
PORTFOLIO_FILTERS = [
    {'name': 'agreement_status', 'field': 'agreement_status', 'label': 'Agreement Status', 'icon': 'fa-file-signature'},
    {'name': 'property_type',    'field': 'property_type',    'label': 'Property Type',    'icon': 'fa-warehouse'},
    {'name': 'region',           'field': 'region',           'label': 'Region',           'icon': 'fa-earth-asia'},
    {'name': 'country',          'field': 'country',          'label': 'Country',          'icon': 'fa-globe', 'lookup': 'country', 'name_only': True, 'parent': 'region'},
    {'name': 'state',            'field': 'state',            'label': 'State',            'icon': 'fa-map',   'lookup': 'state',   'name_only': True, 'parent': 'country'},
    {'name': 'division',         'field': 'division',         'label': 'Division',         'icon': 'fa-sitemap', 'lookup': 'division', 'name_only': True},
    {'name': 'lease_type',       'field': 'lease_type',       'label': 'Lease Type',       'icon': 'fa-handshake'},
    {'name': 'expiry_bucket',    'field': 'expiry_bucket',    'label': 'Lease Expiry',     'icon': 'fa-hourglass-half'},
    {'name': 'end_year',         'field': 'end_year',         'label': 'End Year',         'icon': 'fa-calendar'},
]

# ``order: "chrono"`` is each dimension's natural order: years ascending, the
# expiry buckets from Expired to > 365 days. See services.portfolio._sort.
PORTFOLIO_DIMENSIONS = [
    {'name': 'source',           'field': 'source',           'label': 'Data Source',      'order': 'rows'},
    {'name': 'agreement_status', 'field': 'agreement_status', 'label': 'Agreement Status', 'order': 'rows'},
    {'name': 'property_type',    'field': 'property_type',    'label': 'Property Type',    'order': 'rows'},
    {'name': 'region',           'field': 'region',           'label': 'Region',           'order': 'rows'},
    {'name': 'continent',        'field': 'continent',        'label': 'Continent',        'order': 'rows', 'blank_label': NOT_SET},
    {'name': 'country',          'field': 'country',          'label': 'Country',          'order': 'rows', 'lookup': 'country', 'name_only': True},
    {'name': 'state',            'field': 'state',            'label': 'State',            'order': 'rows', 'lookup': 'state',   'name_only': True},
    {'name': 'city',             'field': 'city',             'label': 'City (ID)',        'order': 'rows'},
    {'name': 'division',         'field': 'division',         'label': 'Division',         'order': 'rows', 'lookup': 'division', 'name_only': True},
    {'name': 'lease_type',       'field': 'lease_type',       'label': 'Lease Type',       'order': 'rows'},
    {'name': 'agreement_type',   'field': 'agreement_type',   'label': 'Agreement Type',   'order': 'rows', 'blank_label': NOT_SET},
    {'name': 'currency',         'field': 'currency',         'label': 'Currency',         'order': 'rows'},
    {'name': 'expiry_bucket',    'field': 'expiry_bucket',    'label': 'Lease Expiry',     'order': 'chrono'},
    {'name': 'end_year',         'field': 'end_year',         'label': 'End Year',         'order': 'chrono'},
    {'name': 'start_year',       'field': 'start_year',       'label': 'Start Year',       'order': 'chrono'},
    {'name': 'landlord',         'field': 'landlord',         'label': 'Landlord',         'order': 'value'},
]

# "value" is the Rent column. The handler's Rent is already in INR (local rent
# x conversion rate), so it adds up across currencies. ``short`` is the name
# gsp_dashboard.js prints in legends and table headers.
PORTFOLIO_METRICS = [
    {'name': 'value', 'series': 'value', 'label': 'Rent (INR)', 'short': 'Rent (INR)', 'format': 'money'},
    {'name': 'rows',  'series': 'rows',  'label': 'Property count', 'short': 'Properties', 'format': 'count'},
    {'name': 'area',  'series': 'area',  'label': 'Total Area', 'format': 'count', 'extra': True},
]

PORTFOLIO_ORDERS = [
    {'name': 'value', 'label': 'Highest rent'},
    {'name': 'rows',  'label': 'Most properties'},
    {'name': 'name',  'label': 'A – Z'},
]

PORTFOLIO_ORDER_NAMES = {'value', 'rows', 'name', 'chrono'}

# The cards above the charts. ``key`` is a cards.extra key, or row_count.
PORTFOLIO_CARDS = [
    {'key': 'row_count',    'label': 'Total Properties',         'format': 'count', 'icon': 'fas fa-city',               'tone': 'blue'},
    {'key': 'live',         'label': 'Live Agreements',          'format': 'count', 'icon': 'fas fa-circle-check',       'tone': 'green'},
    {'key': 'expiring_12m', 'label': 'Live, expiring ≤ 12 months', 'format': 'count', 'icon': 'fas fa-hourglass-half',  'tone': 'amber'},
    # Marked Live although the end date has passed: renewed without the date
    # being updated, or not closed. Either way the register needs a look.
    {'key': 'live_past_end', 'label': 'Live, end date passed',   'format': 'count', 'icon': 'fas fa-triangle-exclamation', 'tone': 'red'},
    {'key': 'rent',         'label': 'Total Rent (INR)',         'format': 'money', 'icon': 'fas fa-indian-rupee-sign', 'tone': 'teal'},
    {'key': 'area',         'label': 'Total Area',               'format': 'count', 'icon': 'fas fa-ruler-combined',    'tone': 'purple'},
    {'key': 'countries',    'label': 'Countries',                'format': 'count', 'icon': 'fas fa-earth-americas',    'tone': 'navy'},
]

PORTFOLIO_DEFAULT_PANELS = [
    {'title': 'Agreement status', 'dimension': 'agreement_status',
     'metric': 'rows', 'chart': 'doughnut', 'limit': None, 'order': 'rows'},
    {'title': 'Lease expiry profile', 'dimension': 'expiry_bucket',
     'metric': 'rows', 'chart': 'column', 'limit': None, 'order': 'chrono'},
    {'title': 'Properties by type', 'dimension': 'property_type',
     'metric': 'rows', 'chart': 'bar', 'limit': 10, 'order': 'rows'},
    {'title': 'Rent by region', 'dimension': 'region',
     'metric': 'value', 'chart': 'doughnut', 'limit': None, 'order': 'value'},
    {'title': 'Top landlords by rent', 'dimension': 'landlord',
     'metric': 'value', 'chart': 'bar', 'limit': 10, 'order': 'value'},
    {'title': 'Rent by state', 'dimension': 'state',
     'metric': 'value', 'chart': 'table', 'limit': None, 'order': 'value'},
    {'title': 'Agreements ending by year', 'dimension': 'end_year',
     'metric': 'rows', 'chart': 'line', 'limit': None, 'order': 'chrono',
     'wide': True},
]

# The Live Data table on the Real Estate Master page, and its Excel export.
# ``key`` is a field of normalise(); country, state and division arrive there
# already turned into names (services.portfolio.table_rows). ``type`` drives
# formatting; ``hidden`` columns start unticked in the column picker,
# ``filter`` columns get a multi-select above the table, and a ``parent``
# filter (State) lists only the values found under what the parent has ticked.
LIVE_COLUMNS = [
    {'key': 'unique_code',      'label': 'Unique Code',      'type': 'text'},
    {'key': 'landlord',         'label': 'Landlord',         'type': 'text'},
    {'key': 'vendor_code',      'label': 'Vendor Code',      'type': 'text', 'hidden': True},
    {'key': 'agreement_status', 'label': 'Agreement Status', 'type': 'text', 'filter': True},
    {'key': 'property_type',    'label': 'Property Type',    'type': 'text', 'filter': True},
    {'key': 'lease_type',       'label': 'Lease Type',       'type': 'text', 'filter': True},
    {'key': 'agreement_type',   'label': 'Agreement Type',   'type': 'text', 'hidden': True},
    {'key': 'region',           'label': 'Region',           'type': 'text', 'hidden': True},
    {'key': 'country',          'label': 'Country',          'type': 'text', 'filter': True},
    {'key': 'state',            'label': 'State',            'type': 'text', 'filter': True, 'parent': 'country'},
    {'key': 'city',             'label': 'City (ID)',        'type': 'text', 'hidden': True},
    {'key': 'division',         'label': 'Division',         'type': 'text', 'filter': True},
    {'key': 'address',          'label': 'Address',          'type': 'text', 'hidden': True},
    {'key': 'area',             'label': 'Total Area',       'type': 'num'},
    {'key': 'rent',             'label': 'Rent (INR)',       'type': 'money'},
    {'key': 'currency',         'label': 'Currency',         'type': 'text'},
    {'key': 'start_date',       'label': 'Start Date',       'type': 'date'},
    {'key': 'end_date',         'label': 'End Date',         'type': 'date'},
    {'key': 'expiry_bucket',    'label': 'Lease Expiry',     'type': 'text', 'filter': True},
    {'key': 'notice_period',    'label': 'Notice Period',    'type': 'text', 'hidden': True},
    {'key': 'contact_person',   'label': 'Contact Person',   'type': 'text', 'hidden': True},
]

__all__ = ['CHART_TYPES', 'PANEL_LIMITS', 'PORTFOLIO_FILTERS',
           'PORTFOLIO_DIMENSIONS', 'PORTFOLIO_METRICS', 'PORTFOLIO_ORDERS',
           'PORTFOLIO_ORDER_NAMES', 'PORTFOLIO_CARDS',
           'PORTFOLIO_DEFAULT_PANELS', 'LIVE_COLUMNS']
