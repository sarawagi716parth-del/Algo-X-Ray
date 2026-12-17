const inrWholeFormatter = new Intl.NumberFormat('en-IN', {
  maximumFractionDigits: 0,
});

const inrPaiseFormatter = new Intl.NumberFormat('en-IN', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

export function formatInr(amountInr: number, showPlus = false, showPaise = false): string {
  if (!Number.isFinite(amountInr)) return '—';
  const rounded = showPaise ? Math.round(amountInr * 100) / 100 : Math.round(amountInr);
  if (Math.abs(rounded) < (showPaise ? 0.005 : 0.5)) {
    return showPaise ? '₹0.00' : '₹0';
  }
  const absFormatted = showPaise
    ? inrPaiseFormatter.format(Math.abs(rounded))
    : inrWholeFormatter.format(Math.abs(rounded));
  if (rounded < 0) return `−₹${absFormatted}`;
  return showPlus ? `+₹${absFormatted}` : `₹${absFormatted}`;
}

export function formatPaise(paise: number, showPlus = false, showPaise = false): string {
  return formatInr(paise / 100, showPlus, showPaise);
}

export function formatIst(isoUtc: string | null | undefined): string {
  if (!isoUtc) return '—';
  const d = new Date(isoUtc);
  if (Number.isNaN(d.getTime())) return '—';
  return (
    d.toLocaleString('en-IN', {
      timeZone: 'Asia/Kolkata',
      day: '2-digit',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    }) + ' IST'
  );
}

export function formatIstShort(isoUtc: string | null | undefined): string {
  if (!isoUtc) return '—';
  const d = new Date(isoUtc);
  if (Number.isNaN(d.getTime())) return '—';
  return (
    d.toLocaleString('en-IN', {
      timeZone: 'Asia/Kolkata',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }) + ' IST'
  );
}
