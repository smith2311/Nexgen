"""
Global Service Procurement — the searchable dropdowns on the Add/Edit card
─────────────────────────────────────────────────────────────────────────────
Country, UoM and Vendor are offered as a searchable list rather than typed
from memory. Each list is a standard set merged with every value already in
the register, so a spelling the business has been using is never missing
from its own dropdown:

    country   the world's countries, the Currency Master's countries, and
              the register's own
    uom       common SAP units of measure, and the register's own
    vendor    the register's Vendor Master, and the register's own

None of them is enforced: the list is a convenience, and a value that is
not on it can still be typed — the same as the upload has always accepted.
"""
from ..models import GspCurrencyMaster, GspModule, GspVendorMaster

# Common units of measure, as the SAP purchase orders behind these sheets
# write them.
UOMS = [
    ("AU", "Activity unit"),
    ("BAG", "Bag"),
    ("BOX", "Box"),
    ("BT", "Bottle"),
    ("CAN", "Canister"),
    ("CS", "Case"),
    ("CM", "Centimetre"),
    ("DAY", "Days"),
    ("DZ", "Dozen"),
    ("EA", "Each"),
    ("FT", "Foot"),
    ("G", "Gram"),
    ("H", "Hour"),
    ("JOB", "Job"),
    ("KG", "Kilogram"),
    ("KM", "Kilometre"),
    ("L", "Litre"),
    ("LOT", "Lot"),
    ("LS", "Lump sum"),
    ("M", "Metre"),
    ("M2", "Square metre"),
    ("M3", "Cubic metre"),
    ("MON", "Months"),
    ("MTR", "Metre"),
    ("ML", "Millilitre"),
    ("MM", "Millimetre"),
    ("NOS", "Numbers"),
    ("PAA", "Pair"),
    ("PAC", "Pack"),
    ("PC", "Piece"),
    ("RL", "Roll"),
    ("ROL", "Roll"),
    ("SET", "Set"),
    ("SQF", "Square foot"),
    ("TO", "Tonne"),
    ("TRP", "Trip"),
    ("YR", "Years"),
]

COUNTRIES = [
    "Afghanistan", "Albania", "Algeria", "Andorra", "Angola", "Argentina",
    "Armenia", "Australia", "Austria", "Azerbaijan", "Bahamas", "Bahrain",
    "Bangladesh", "Barbados", "Belarus", "Belgium", "Belize", "Benin",
    "Bhutan", "Bolivia", "Bosnia and Herzegovina", "Botswana", "Brazil",
    "Brunei", "Bulgaria", "Burkina Faso", "Burundi", "Cambodia", "Cameroon",
    "Canada", "Cape Verde", "Central African Republic", "Chad", "Chile",
    "China", "Colombia", "Comoros", "Congo", "Costa Rica", "Côte d'Ivoire",
    "Croatia", "Cuba", "Cyprus", "Czech Republic",
    "Democratic Republic of the Congo", "Denmark", "Djibouti", "Dominica",
    "Dominican Republic", "Ecuador", "Egypt", "El Salvador",
    "Equatorial Guinea", "Eritrea", "Estonia", "Eswatini", "Ethiopia", "Fiji",
    "Finland", "France", "Gabon", "Gambia", "Georgia", "Germany", "Ghana",
    "Greece", "Grenada", "Guatemala", "Guinea", "Guinea-Bissau", "Guyana",
    "Haiti", "Honduras", "Hong Kong", "Hungary", "Iceland", "India",
    "Indonesia", "Iran", "Iraq", "Ireland", "Israel", "Italy", "Jamaica",
    "Japan", "Jordan", "Kazakhstan", "Kenya", "Kiribati", "Kuwait",
    "Kyrgyzstan", "Laos", "Latvia", "Lebanon", "Lesotho", "Liberia", "Libya",
    "Liechtenstein", "Lithuania", "Luxembourg", "Macau", "Madagascar",
    "Malawi", "Malaysia", "Maldives", "Mali", "Malta", "Marshall Islands",
    "Mauritania", "Mauritius", "Mexico", "Micronesia", "Moldova", "Monaco",
    "Mongolia", "Montenegro", "Morocco", "Mozambique", "Myanmar", "Namibia",
    "Nauru", "Nepal", "Netherlands", "New Zealand", "Nicaragua", "Niger",
    "Nigeria", "North Korea", "North Macedonia", "Norway", "Oman", "Pakistan",
    "Palau", "Palestine", "Panama", "Papua New Guinea", "Paraguay", "Peru",
    "Philippines", "Poland", "Portugal", "Qatar", "Romania", "Russia",
    "Rwanda", "Saint Kitts and Nevis", "Saint Lucia",
    "Saint Vincent and the Grenadines", "Samoa", "San Marino",
    "Sao Tome and Principe", "Saudi Arabia", "Senegal", "Serbia",
    "Seychelles", "Sierra Leone", "Singapore", "Slovakia", "Slovenia",
    "Solomon Islands", "Somalia", "South Africa", "South Korea",
    "South Sudan", "Spain", "Sri Lanka", "Sudan", "Suriname", "Sweden",
    "Switzerland", "Syria", "Taiwan", "Tajikistan", "Tanzania", "Thailand",
    "Timor-Leste", "Togo", "Tonga", "Trinidad and Tobago", "Tunisia",
    "Turkey", "Turkmenistan", "Tuvalu", "Uganda", "Ukraine",
    "United Arab Emirates", "United Kingdom", "United States", "Uruguay",
    "Uzbekistan", "Vanuatu", "Vatican City", "Venezuela", "Vietnam", "Yemen",
    "Zambia", "Zimbabwe",
]

# Which lists each register offers. A field outside this is refused, so the
# endpoint cannot be asked for the distinct values of an arbitrary column.
FIELDS = {
    GspModule.DOMESTIC: ("uom", "vendor"),
    GspModule.SUBSIDIARIES: ("country", "uom", "vendor"),
}


def _merge(options, extra):
    """``options`` plus every value in ``extra`` not already there, ignoring
    case — the standard spelling wins over the register's."""
    seen = {o["value"].casefold() for o in options}
    for value in extra:
        value = (value or "").strip()
        if value and value.casefold() not in seen:
            seen.add(value.casefold())
            options.append({"value": value, "label": ""})
    return options


def _in_register(queryset, field):
    return (queryset.exclude(**{field: ""}).order_by()
            .values_list(field, flat=True).distinct())


def options(module, field, queryset):
    """
    ``[{"value", "label"}]`` for one dropdown, sorted by value. ``label``
    is a hint shown beside the value ("Kilogram" beside KG), or "".
    ``queryset`` is the register as the caller may see it.
    """
    if field == "country":
        found = [{"value": c, "label": ""} for c in COUNTRIES]
        found = _merge(found, GspCurrencyMaster.objects
                       .values_list("country", flat=True))
    elif field == "uom":
        found = [{"value": code, "label": name} for code, name in UOMS]
    elif field == "vendor":
        found = _merge([], GspVendorMaster.objects.filter(module=module)
                       .values_list("name", flat=True))
    else:
        return []
    found = _merge(found, _in_register(queryset, field))
    return sorted(found, key=lambda o: o["value"].casefold())
