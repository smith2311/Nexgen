function formatMaterialReworkPreviewCell(value, header) {
    const normalizedHeader = String(header ?? '')
        .trim()
        .toLowerCase()
        .replace(/[._]/g, ' ')
        .replace(/\s+/g, ' ');
    const dateHeaders = [
        'mfg date',
        'manufacturing date',
        'manufacture date',
        'exp date',
        'expiry date',
        'expiry',
        'expiration date',
    ];

    if (dateHeaders.includes(normalizedHeader)
            && typeof value === 'number'
            && Number.isFinite(value)
            && value > 0) {
        const date = XLSX.SSF.parse_date_code(value);
        if (date && date.y && date.m && date.d) {
            const year = String(date.y).padStart(4, '0');
            const month = String(date.m).padStart(2, '0');
            const day = String(date.d).padStart(2, '0');
            return `${year}-${month}-${day}`;
        }
    }

    return value ?? '';
}
