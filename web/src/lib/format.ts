const numberFormat = new Intl.NumberFormat('ru-RU');

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null || !Number.isFinite(bytes)) return '—';
  const units = ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ'];
  let value = bytes;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  const digits = index === 0 ? 0 : value >= 100 ? 0 : 1;
  return value.toLocaleString('ru-RU', { maximumFractionDigits: digits }) + ' ' + units[index];
}

export function formatNumber(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—';
  return numberFormat.format(value);
}

export function formatPercent(value: number | null | undefined, digits = 1): string {
  if (value == null || !Number.isFinite(value)) return '—';
  return value.toLocaleString('ru-RU', { maximumFractionDigits: digits }) + ' %';
}

export function formatMs(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—';
  return Math.round(value).toLocaleString('ru-RU') + ' мс';
}

export function formatIsoDate(value: string): string | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return null;
  return `${match[3]}.${match[2]}.${match[1]}`;
}

export function formatDate(value: string | number | null | undefined): string {
  if (value == null || value === '') return '—';
  let date: Date;
  if (typeof value === 'number') {
    date = new Date(value < 1e12 ? value * 1000 : value);
  } else if (/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return formatIsoDate(value) || value;
  } else if (/^\d{10,13}$/.test(value)) {
    const numeric = Number(value);
    date = new Date(numeric < 1e11 ? numeric * 1000 : numeric);
  } else {
    date = new Date(value);
  }
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric' });
}

export function formatDateTime(value: string | number | null | undefined): string {
  if (value == null || value === '') return '—';
  let date: Date;
  if (typeof value === 'number') date = new Date(value < 1e12 ? value * 1000 : value);
  else if (/^\d{10,13}$/.test(value)) {
    const numeric = Number(value);
    date = new Date(numeric < 1e11 ? numeric * 1000 : numeric);
  } else date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString('ru-RU', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function formatTime(tsSeconds: number): string {
  return new Date(tsSeconds * 1000).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
}

export function formatShortDate(tsSeconds: number): string {
  return new Date(tsSeconds * 1000).toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' });
}

export const MONTH_NAMES = [
  'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
  'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь',
];

export function monthName(month: number | undefined | null): string {
  if (!month || month < 1 || month > 12) return '';
  return MONTH_NAMES[month - 1];
}

export function relativeTime(tsSeconds: number | undefined | null): string {
  if (!tsSeconds) return 'нет данных';
  const seconds = Math.max(0, Math.round(Date.now() / 1000 - tsSeconds));
  if (seconds < 60) return `${seconds} с назад`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} мин назад`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)} ч назад`;
  return `${Math.round(seconds / 86400)} дн назад`;
}

export function fileExtension(name: string): string {
  const index = name.lastIndexOf('.');
  return index >= 0 ? name.slice(index + 1).toLowerCase() : '';
}

export function isImageFile(name: string, type: string): boolean {
  if (type.startsWith('image/')) return true;
  return ['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'svg'].includes(fileExtension(name));
}

export function isTextFile(name: string, type: string): boolean {
  if (type.startsWith('text/')) return true;
  return ['csv', 'txt', 'json', 'md', 'tsv'].includes(fileExtension(name));
}
