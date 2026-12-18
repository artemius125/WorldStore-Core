import { useCallback, useEffect, useMemo, useState } from 'react';
import { ApiError } from '../api';
import type {
  GrowthPoint,
  IntegrityReport,
  MetricSample,
  Section,
  StatusData,
  StorageReport,
  TokenInfo,
  WatchdogReport,
  GrowthReport,
} from '../types';
import { useApi } from '../context';
import { Icon } from '../components/Icon';
import { AreaChart, seriesStats, type ChartPoint, type ChartSeries } from '../components/Charts';
import { TokenManager } from '../components/TokenList';
import {
  formatBytes, formatDateTime, formatMs, formatPercent, formatShortDate, formatTime, relativeTime,
} from '../lib/format';
import { COMPONENT_LABELS, eventLabel, eventLevel, type EventLevel } from '../lib/labels';

const PERIODS: [number, string][] = [[300, '5 минут'], [900, '15 минут'], [3600, '1 час']];
const COLORS = {
  brand: '#0f7b6c',
  blue: '#2563eb',
  amber: '#d97706',
  red: '#dc2626',
  violet: '#7c3aed',
  cyan: '#0891b2',
  indigo: '#4f46e5',
};

type StatePageProps = {
  navigate: (patch: { page: 'state' | 'access' }) => void;
};

function MetricCard({
  title,
  icon,
  value,
  detail,
  series,
  from,
  to,
  formatY,
  stats,
  alert,
  emptyNote,
  fixedMax,
}: {
  title: string;
  icon: string;
  value: string;
  detail: string;
  series: ChartSeries[];
  from: number;
  to: number;
  formatY: (value: number) => string;
  stats: string;
  alert?: boolean;
  emptyNote?: string;
  fixedMax?: number;
}) {
  const pointCount = series[0]?.points.filter((p) => p.v != null && p.t >= from && p.t <= to).length || 0;
  return (
    <section className={`card min-w-0 p-4 sm:p-5 ${alert ? 'border-red-200 ring-1 ring-red-100' : ''}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-slate-100 text-slate-600">
            <Icon name={icon} className="h-4 w-4" />
          </span>
          <h3 className="truncate text-sm font-semibold text-slate-700">{title}</h3>
        </div>
      </div>
      <div className="mt-3 flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <strong className="text-2xl font-bold tracking-tight text-slate-900">{value}</strong>
      </div>
      <p className="mt-1 text-xs leading-5 text-slate-500">{detail}</p>
      <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1.5">
        {series.map((item) => (
          <span key={item.name} className="inline-flex items-center gap-1.5 text-xs text-slate-500">
            <svg viewBox="0 0 10 10" className="h-2.5 w-2.5 shrink-0" aria-hidden="true">
              <circle cx="5" cy="5" r="4.5" fill={item.color} />
            </svg>
            {item.name}
          </span>
        ))}
      </div>
      <div className="mt-3">
        <AreaChart
          series={series}
          from={from}
          to={to}
          height={158}
          formatY={formatY}
          formatX={(t) => formatTime(t)}
          fixedMax={fixedMax}
          ariaLabel={title}
        />
      </div>
      <div className="mt-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-xs text-slate-500">
        <span>{stats}</span>
        {pointCount < 2 ? <span>Собираем историю — замеров: {pointCount}</span> : null}
      </div>
      {emptyNote ? <p className="mt-1 text-xs text-slate-500">{emptyNote}</p> : null}
    </section>
  );
}

function TaskRow({
  icon,
  title,
  level,
  label,
  detail,
}: {
  icon: string;
  title: string;
  level: 'ok' | 'warn' | 'bad';
  label: string;
  detail: string;
}) {
  const badge = level === 'ok' ? 'badge-green' : level === 'warn' ? 'badge-amber' : 'badge-red';
  const iconClass = level === 'ok'
    ? 'bg-emerald-50 text-emerald-700'
    : level === 'warn'
      ? 'bg-amber-50 text-amber-700'
      : 'bg-red-50 text-red-700';
  return (
    <div className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-white p-3.5 sm:flex-row sm:items-start sm:justify-between">
      <div className="flex min-w-0 items-start gap-3">
        <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${iconClass}`}>
          <Icon name={icon} className="h-4 w-4" />
        </span>
        <div className="min-w-0">
          <p className="text-sm font-semibold text-slate-800">{title}</p>
          <p className="mt-1 text-xs leading-5 text-slate-500">{detail}</p>
        </div>
      </div>
      <span className={`${badge} shrink-0 self-start`}>{label}</span>
    </div>
  );
}

function signedBytes(value: number | null | undefined): string {
  if (value == null) return '—';
  const sign = value < 0 ? '−' : value > 0 ? '+' : '';
  return sign + formatBytes(Math.abs(value));
}

function verdictFor(status: StatusData) {
  const issues: { text: string; level: 'warn' | 'bad' }[] = [];
  const add = (text: string, level: 'warn' | 'bad' = 'warn') => {
    if (!issues.some((item) => item.text === text)) issues.push({ text, level });
  };
  const product = status.product || null;
  if (!product) {
    add('Нет свежих замеров серверных контейнеров. Проверьте сбор статистики на сервере.');
  } else {
    if (Math.floor(Date.now() / 1000) - product.timestamp > 300) {
      add('Серверные замеры устарели. Проверьте сбор статистики на сервере.');
    }
    if (product.api_ok === false) add('API не прошёл проверку состояния контейнера.', 'bad');
    if (product.db_ok === false) add('PostgreSQL не прошёл проверку состояния контейнера.', 'bad');
    if (product.disk_at == null) add('Не удалось измерить каталоги данных.', 'warn');
  }
  if (status.rls == null) add('База данных не ответила. Проверьте PostgreSQL.', 'bad');
  else if (!status.rls) add('Проверьте ограничения доступа к строкам базы.', 'bad');
  if (status.errors) add('Есть ошибки сервера 5xx за последние запросы. Проверьте события ниже.', 'bad');
  if (status.disk_free == null) {
    add('Не удалось получить сведения о диске.', 'bad');
  } else if (status.disk_total) {
    const ratio = status.disk_free / status.disk_total;
    if (ratio < 0.1) add('Свободно меньше 10% диска.', 'bad');
    else if (ratio < 0.2) add('Свободно меньше 20% диска.', 'warn');
  }
  if (status.host && status.host.total && status.host.available / status.host.total < 0.1) {
    add('Доступно меньше 10% памяти сервера.', 'warn');
  }
  const watchdog = status.watchdog;
  if (!watchdog || watchdog.stale) {
    add('Нет свежего отчёта наблюдателя.');
  } else {
    for (const issue of watchdog.issues || []) {
      add(eventLabel(issue) + '.', /down|failed|corrupt|missing|critical/.test(issue) ? 'bad' : 'warn');
    }
    if (watchdog.state === 'critical') add('Наблюдатель сообщает о сбое.', 'bad');
    else if (watchdog.state === 'warning' && !(watchdog.issues || []).length) {
      add('Наблюдатель сообщает о предупреждении.');
    }
  }
  const integrity = status.integrity;
  if (!integrity || integrity.stale) {
    add('Нет свежей проверки целостности.');
  } else if (integrity.last_failed || integrity.missing || integrity.corrupt || integrity.errors || integrity.db_errors) {
    const parts = [
      integrity.missing && `отсутствуют ${integrity.missing}`,
      integrity.corrupt && `повреждены ${integrity.corrupt}`,
      integrity.errors && `ошибок ${integrity.errors}`,
      integrity.db_errors && `ошибок базы ${integrity.db_errors}`,
    ].filter(Boolean);
    add(
      'Целостность вложений: ' + (parts.length ? parts.join(', ') : 'обнаружены расхождения') + '.',
      integrity.missing || integrity.corrupt || integrity.errors || integrity.db_errors ? 'bad' : 'warn',
    );
  }
  const growth = status.growth;
  if (!growth || growth.stale) {
    add('Нет свежих сведений о росте хранилища.');
  } else if (growth.days_left != null && growth.days_left < 30) {
    add('По прогнозу место может закончиться менее чем через 30 дней.');
  }
  const hasBad = issues.some((item) => item.level === 'bad');
  const level = hasBad ? 'bad' : issues.length ? 'warn' : 'ok';
  const title = level === 'ok' ? 'Всё в порядке' : level === 'bad' ? 'Есть сбой' : 'Требует внимания';
  const checked = product?.timestamp ? ` · Проверено в ${formatTime(product.timestamp)}` : '';
  const subtitle = level === 'ok'
    ? 'API, база данных и фоновые проверки работают штатно.' + checked
    : hasBad
      ? 'Найдены проблемы, требующие внимания. Ниже — что проверить в первую очередь.' + checked
      : 'Есть замечания, которые стоит проверить. Ниже — список.' + checked;
  return { level, title, subtitle, issues };
}

export function StatePage({ navigate }: StatePageProps) {
  const api = useApi();
  const [status, setStatus] = useState<StatusData | null>(null);
  const [tokens, setTokens] = useState<TokenInfo[]>([]);
  const [tokensError, setTokensError] = useState('');
  const [sections, setSections] = useState<Section[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [lastUpdated, setLastUpdated] = useState<number | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);
  const [period, setPeriod] = useState(900);
  const [eventFilter, setEventFilter] = useState<'all' | 'important' | 'bad'>('all');
  const [storage, setStorage] = useState<StorageReport | null>(null);
  const [storageLoading, setStorageLoading] = useState(false);
  const [storageError, setStorageError] = useState('');

  useEffect(() => {
    document.title = 'Состояние · WorldStore';
    return () => { document.title = 'WorldStore · Хранилище'; };
  }, []);

  const loadTokens = useCallback(async () => {
    setTokensError('');
    try {
      const list = await api.get<TokenInfo[]>('/v3/tokens');
      setTokens(list);
    } catch (err) {
      setTokensError((err as Error)?.message || 'Не удалось загрузить ключи доступа.');
    }
  }, [api]);

  useEffect(() => {
    const controller = new AbortController();
    api.get<{ sections: Section[] }>('/v3/ui/catalog', { signal: controller.signal })
      .then((response) => { if (!controller.signal.aborted) setSections(response.sections); })
      .catch(() => {});
    return () => controller.abort();
  }, [api]);

  useEffect(() => {
    let stopped = false;
    let timer: number | undefined;
    let controller: AbortController | null = null;
    let delay = 10000;
    let inFlight = false;

    async function tick() {
      if (stopped || inFlight || document.hidden) return;
      inFlight = true;
      controller = new AbortController();
      try {
        const [nextStatus, nextTokens] = await Promise.all([
          api.get<StatusData>('/v3/admin/status', { signal: controller.signal }),
          api.get<TokenInfo[]>('/v3/tokens', { signal: controller.signal }).catch((err) => {
            if (err?.name === 'AbortError') throw err;
            setTokensError((err as Error)?.message || 'Не удалось загрузить ключи доступа.');
            return null;
          }),
        ]);
        if (stopped || controller.signal.aborted) return;
        setStatus(nextStatus);
        if (nextTokens) {
          setTokens(nextTokens);
          setTokensError('');
        }
        setError('');
        setLastUpdated(Date.now());
        delay = 10000;
      } catch (err) {
        if (!stopped && (err as Error)?.name !== 'AbortError') {
          setError((err as Error)?.message || 'Не удалось получить состояние сервера.');
          delay = Math.min(60000, Math.max(15000, delay * 2));
        }
      } finally {
        inFlight = false;
        if (!stopped) {
          setLoading(false);
          timer = window.setTimeout(tick, delay);
        }
      }
    }

    tick();
    const onVisible = () => {
      if (!document.hidden && !stopped && !inFlight) {
        if (timer) window.clearTimeout(timer);
        tick();
      }
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      stopped = true;
      if (timer) window.clearTimeout(timer);
      controller?.abort();
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [api, refreshTick]);

  const verdict = useMemo(() => (status ? verdictFor(status) : null), [status]);
  const history = useMemo(() => {
    const rows = Array.isArray(status?.metrics_history) ? status!.metrics_history : [];
    return rows
      .filter((row) => row && Number.isFinite(row.timestamp))
      .slice()
      .sort((a, b) => a.timestamp - b.timestamp);
  }, [status]);

  const lastSample = history.length ? history[history.length - 1] : null;
  const lastTs = lastSample ? lastSample.timestamp : Math.floor(Date.now() / 1000);
  const from = lastTs - period;
  const to = lastTs;
  const product = status?.product || null;

  const metricData = useMemo(() => {
    if (!status) return null;
    const points = (field: keyof MetricSample): ChartPoint[] =>
      history.map((row) => {
        const value = row[field];
        return { t: row.timestamp, v: typeof value === 'number' && Number.isFinite(value) ? value : null };
      });
    const diskPoints: ChartPoint[] = history.map((row) => ({
      t: row.timestamp,
      v: row.disk_used != null && row.disk_total ? (row.disk_used / row.disk_total) * 100 : null,
    }));
    const cpuMain: ChartSeries = {
      name: 'WorldStore', color: COLORS.brand, points: points('cpu'), fill: true,
    };
    const cpuHost: ChartSeries = { name: 'Сервер', color: COLORS.blue, points: points('host_cpu') };
    const memoryTotal: ChartSeries = {
      name: 'Всего WorldStore', color: COLORS.brand, points: points('ram'), fill: true,
    };
    const memoryDb: ChartSeries = { name: 'PostgreSQL', color: COLORS.blue, points: points('db_ram') };
    const memoryApi: ChartSeries = { name: 'API', color: COLORS.amber, points: points('api_ram') };
    const diskSeries: ChartSeries = {
      name: 'Занято диска', color: COLORS.violet, points: diskPoints, fill: true,
    };
    const apiSeries: ChartSeries = {
      name: '95% ответов API', color: COLORS.blue, points: points('p95_ms'), fill: true,
    };
    const dbSeries: ChartSeries = {
      name: 'Отклик PostgreSQL', color: COLORS.indigo, points: points('db_ms'), fill: true,
    };
    const errorSeries: ChartSeries = {
      name: 'Ошибки 5xx', color: COLORS.red, points: points('errors'), fill: true,
    };
    const pctAxis = (value: number) => formatPercent(value, 0);
    const pctValue = (value: number | null | undefined) => formatPercent(value, 1);
    const msAxis = (value: number) => Math.round(value) + ' мс';
    const errorAxis = (value: number) => (value === 0 ? '0' : value < 1 ? value.toFixed(1) : String(Math.round(value)));
    const bytesAxis = (value: number) => formatBytes(value);
    return {
      cpu: {
        value: pctValue(product?.cpu ?? lastSample?.cpu),
        detail: `WorldStore ${pctValue(product?.cpu ?? lastSample?.cpu)} · сервер ${pctValue(product?.host_cpu ?? lastSample?.host_cpu)}`,
        series: [cpuMain, cpuHost],
        formatY: pctAxis,
        stats: seriesStats([cpuMain], from, to, pctValue),
      },
      memory: {
        value: formatBytes(product?.ram ?? lastSample?.ram),
        detail: `API ${formatBytes(product?.api_ram ?? lastSample?.api_ram)} · PostgreSQL ${formatBytes(product?.db_ram ?? lastSample?.db_ram)}${status.host ? ' · свободно ' + formatBytes(status.host.available) : ''}`,
        series: [memoryTotal, memoryDb, memoryApi],
        formatY: bytesAxis,
        stats: seriesStats([memoryTotal], from, to, bytesAxis),
      },
      disk: {
        value: status.disk_free == null ? '—' : formatBytes(status.disk_free) + ' свободно',
        detail: status.disk_total
          ? `Занято ${formatBytes(status.disk_used)} из ${formatBytes(status.disk_total)}`
          : 'Нет данных о диске',
        series: [diskSeries],
        formatY: pctAxis,
        stats: seriesStats([diskSeries], from, to, pctAxis),
        fixedMax: 100,
      },
      api: {
        value: formatMs(status.p95_ms),
        detail: `${status.requests ?? 0} запросов · ${status.errors ?? 0} ошибок 5xx`,
        series: [apiSeries],
        formatY: msAxis,
        stats: seriesStats([apiSeries], from, to, msAxis),
      },
      db: {
        value: status.rls == null ? 'Нет связи' : formatMs(status.db_ms),
        detail: `База ${formatBytes(status.db_bytes)} · подключений ${status.connections ?? '—'}`,
        series: [dbSeries],
        formatY: msAxis,
        stats: seriesStats([dbSeries], from, to, msAxis),
      },
      errors: {
        value: String(status.errors ?? 0),
        detail: `HTTP 5xx · последние ${status.requests ?? 0} запросов`,
        series: [errorSeries],
        formatY: errorAxis,
        stats: seriesStats([errorSeries], from, to, errorAxis),
        alert: (status.errors ?? 0) > 0,
      },
    };
  }, [status, history, product, lastSample, from, to]);

  async function scanStorage() {
    setStorageLoading(true);
    setStorageError('');
    try {
      const result = await api.get<StorageReport>('/v3/admin/storage');
      setStorage(result);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setStorageError('Подсчёт уже идёт. Повторите через несколько секунд.');
      } else {
        setStorageError('Не удалось завершить подсчёт. Повторите при меньшей нагрузке.');
      }
    } finally {
      setStorageLoading(false);
    }
  }

  if (loading && !status) {
    return (
      <div className="space-y-6" aria-busy="true" aria-label="Загрузка состояния">
        <div className="h-8 w-48 animate-pulse rounded-lg bg-slate-200/70" />
        <div className="h-36 animate-pulse rounded-2xl bg-slate-200/60" />
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 6 }).map((_, index) => (
            <div key={index} className="h-64 animate-pulse rounded-2xl bg-slate-200/60" />
          ))}
        </div>
        <div className="h-56 animate-pulse rounded-2xl bg-slate-200/60" />
      </div>
    );
  }

  if (!status) {
    return (
      <div className="card flex flex-col items-center px-5 py-16 text-center" role="alert">
        <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-red-50 text-red-600">
          <Icon name="alert" className="h-6 w-6" />
        </div>
        <h1 className="mt-4 text-lg font-semibold text-slate-900">Не удалось получить состояние</h1>
        <p className="mt-1.5 max-w-md text-sm leading-6 text-slate-500">
          {error || 'Сервер не ответил. Проверьте соединение и повторите попытку.'}
        </p>
        <button type="button" className="btn-primary mt-5" onClick={() => { setLoading(true); setRefreshTick((value) => value + 1); }}>
          <Icon name="refresh" className="h-4 w-4" />
          Повторить
        </button>
      </div>
    );
  }

  const verdictStyle = verdict?.level === 'ok'
    ? { card: 'border-emerald-200 bg-emerald-50/70', icon: 'bg-emerald-600', text: 'text-emerald-900' }
    : verdict?.level === 'warn'
      ? { card: 'border-amber-200 bg-amber-50/80', icon: 'bg-amber-500', text: 'text-amber-950' }
      : { card: 'border-red-200 bg-red-50/80', icon: 'bg-red-600', text: 'text-red-950' };
  const verdictIcon = verdict?.level === 'ok' ? 'checkCircle' : verdict?.level === 'warn' ? 'alert' : 'xCircle';

  const growth = status.growth || null;
  const growthRows: GrowthPoint[] = ((growth?.history || []) as GrowthPoint[])
    .filter((row) => row && Number.isFinite(row.timestamp))
    .slice()
    .sort((a, b) => a.timestamp - b.timestamp);
  const growthLast = growthRows.length ? growthRows[growthRows.length - 1].timestamp : null;
  const growthFrom = growthRows.length > 1 ? growthRows[0].timestamp : (growthLast ? growthLast - 86400 : 0);
  const growthTo = growthLast ? (growthRows.length > 1 ? growthLast : growthLast + 1) : 1;
  const growthSeries: ChartSeries[] = [{
    name: 'Занято базой и файлами',
    color: COLORS.brand,
    fill: true,
    points: growthRows.map((row) => ({ t: row.timestamp, v: (row.pg || 0) + (row.data || 0) })),
  }];

  const recordsByKind = status.records_by_kind || [];
  const totalRecords = recordsByKind.reduce((sum, row) => sum + row.count, 0);
  const filesCount = recordsByKind.filter((row) => row.kind === 'file').reduce((sum, row) => sum + row.count, 0);
  const structure: { label: string; count: number }[] = [];
  for (const section of sections) {
    structure.push({ label: section.title, count: section.count });
  }
  if (!structure.length) {
    const docCount = recordsByKind.filter((row) => row.kind === 'Document').reduce((sum, row) => sum + row.count, 0);
    const bankCount = recordsByKind.filter((row) => row.kind === 'BankExpenseExport').reduce((sum, row) => sum + row.count, 0);
    if (docCount || recordsByKind.some((row) => row.kind === 'Document')) structure.push({ label: 'Документы', count: docCount });
    if (bankCount || recordsByKind.some((row) => row.kind === 'BankExpenseExport')) structure.push({ label: 'Банковские выгрузки', count: bankCount });
  }
  if (filesCount || recordsByKind.some((row) => row.kind === 'file')) {
    structure.push({ label: 'Вложения', count: filesCount });
  }
  const knownRecords = structure.reduce((sum, row) => sum + row.count, 0);
  if (totalRecords > knownRecords) {
    structure.push({ label: 'Служебные данные', count: totalRecords - knownRecords });
  }
  const maxStructure = Math.max(1, ...structure.map((row) => row.count));

  const rawEvents: { ts: number; kind: string; code: number; ms: number; component: string }[] = [];
  for (const row of status.events || []) {
    const [ts, kind, code, ms, component] = row;
    rawEvents.push({
      ts,
      kind,
      code: code || 0,
      ms: ms || 0,
      component: component ? (COMPONENT_LABELS[component] || 'Сервер') : 'API',
    });
  }
  for (const [ts, kind] of status.watchdog?.events || []) {
    rawEvents.push({ ts, kind, code: 0, ms: 0, component: 'Наблюдатель' });
  }
  rawEvents.sort((a, b) => b.ts - a.ts);
  const events = rawEvents.map((row) => ({
    ...row,
    label: eventLabel(row.kind),
    level: eventLevel(row.kind) as EventLevel,
  }));
  const eventCounts = {
    all: events.length,
    important: events.filter((row) => row.level !== 'info').length,
    bad: events.filter((row) => row.level === 'bad').length,
  };
  const shownEvents = events.filter((row) => (
    eventFilter === 'all' ? true : eventFilter === 'bad' ? row.level === 'bad' : row.level !== 'info'
  ));

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">Состояние</h1>
          <p className="mt-1.5 max-w-2xl text-sm leading-6 text-slate-500">
            Пульт владельца: сервер, база данных, вложения, фоновые задачи и доступы.
          </p>
          {lastUpdated ? (
            <p className="mt-1 text-xs text-slate-500">
              Последнее обновление: {new Date(lastUpdated).toLocaleTimeString('ru-RU')}
            </p>
          ) : null}
        </div>
        <button
          type="button"
          className="btn-secondary shrink-0 self-start"
          onClick={() => setRefreshTick((value) => value + 1)}
        >
          <Icon name="refresh" className="h-4 w-4" />
          Обновить
        </button>
      </div>

      {error ? (
        <div role="alert" className="flex items-start gap-2.5 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          <Icon name="alert" className="mt-0.5 h-4 w-4 shrink-0" />
          <span>Не удалось обновить данные. Показываем последние полученные сведения. {error}</span>
        </div>
      ) : null}

      {verdict ? (
        <section className={`rounded-2xl border p-5 sm:p-6 ${verdictStyle.card}`}>
          <div className="flex flex-col gap-4 sm:flex-row sm:items-start">
            <div className={`flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl text-white ${verdictStyle.icon}`}>
              <Icon name={verdictIcon} className="h-6 w-6" />
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2.5">
                <h2 className={`text-xl font-bold tracking-tight sm:text-2xl ${verdictStyle.text}`}>{verdict.title}</h2>
                {verdict.issues.length ? (
                  <span className="badge bg-white/70 text-slate-700 ring-slate-300/70">
                    Замечаний: {verdict.issues.length}
                  </span>
                ) : null}
              </div>
              <p className={`mt-1 text-sm leading-6 ${verdictStyle.text} opacity-80`}>{verdict.subtitle}</p>
              {verdict.issues.length ? (
                <ul className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-2">
                  {verdict.issues.map((issue) => (
                    <li
                      key={issue.text}
                      className="flex items-start gap-2 rounded-xl bg-white/65 px-3 py-2 text-sm leading-5 text-slate-700 ring-1 ring-inset ring-slate-200/70"
                    >
                      <Icon
                        name={issue.level === 'bad' ? 'xCircle' : 'alert'}
                        className={`mt-0.5 h-4 w-4 shrink-0 ${issue.level === 'bad' ? 'text-red-600' : 'text-amber-600'}`}
                      />
                      <span>{issue.text}</span>
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          </div>
        </section>
      ) : null}

      <section aria-labelledby="resources-title">
        <div className="mb-3 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 id="resources-title" className="text-lg font-semibold tracking-tight text-slate-900">Ресурсы и отклик</h2>
            <p className="mt-0.5 text-xs text-slate-500">
              История копится в памяти API; после перезапуска начинается заново. Замер раз в 5 секунд.
            </p>
          </div>
          <div className="inline-flex shrink-0 self-start rounded-xl border border-slate-200 bg-slate-100 p-1 sm:self-auto" role="group" aria-label="Период графиков">
            {PERIODS.map(([seconds, label]) => (
              <button
                key={seconds}
                type="button"
                className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
                  period === seconds ? 'bg-white text-brand-700 shadow-sm' : 'text-slate-500 hover:text-slate-800'
                }`}
                aria-pressed={period === seconds}
                onClick={() => setPeriod(seconds)}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
        {metricData ? (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            <MetricCard
              title="Процессор"
              icon="cpu"
              value={metricData.cpu.value}
              detail={metricData.cpu.detail}
              series={metricData.cpu.series}
              from={from}
              to={to}
              formatY={metricData.cpu.formatY}
              stats={metricData.cpu.stats}
            />
            <MetricCard
              title="Оперативная память"
              icon="memory"
              value={metricData.memory.value}
              detail={metricData.memory.detail}
              series={metricData.memory.series}
              from={from}
              to={to}
              formatY={metricData.memory.formatY}
              stats={metricData.memory.stats}
            />
            <MetricCard
              title="Диск сервера"
              icon="disk"
              value={metricData.disk.value}
              detail={metricData.disk.detail}
              series={metricData.disk.series}
              from={from}
              to={to}
              formatY={metricData.disk.formatY}
              stats={metricData.disk.stats}
              fixedMax={metricData.disk.fixedMax}
            />
            <MetricCard
              title="Ответ API · 95%"
              icon="clock"
              value={metricData.api.value}
              detail={metricData.api.detail}
              series={metricData.api.series}
              from={from}
              to={to}
              formatY={metricData.api.formatY}
              stats={metricData.api.stats}
            />
            <MetricCard
              title="PostgreSQL"
              icon="database"
              value={metricData.db.value}
              detail={metricData.db.detail}
              series={metricData.db.series}
              from={from}
              to={to}
              formatY={metricData.db.formatY}
              stats={metricData.db.stats}
            />
            <MetricCard
              title="Ошибки сервера · 5xx"
              icon="serverAlert"
              value={metricData.errors.value}
              detail={metricData.errors.detail}
              series={metricData.errors.series}
              from={from}
              to={to}
              formatY={metricData.errors.formatY}
              stats={metricData.errors.stats}
              alert={metricData.errors.alert}
            />
          </div>
        ) : null}
      </section>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        <section className="card min-w-0 p-5 sm:p-6">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-base font-semibold text-slate-900">Рост хранилища · 30 дней</h2>
            {growth ? (
              <span className="text-xs text-slate-500">
                {growth.stale ? 'Отчёт устарел' : 'Обновлён ' + relativeTime(growth.timestamp)}
              </span>
            ) : null}
          </div>
          <p className="mt-1.5 text-sm leading-6 text-slate-500">
            {growth
              ? `С предыдущего дня: ${signedBytes(growth.daily)} · за 30 дней: ${signedBytes(growth.monthly)} · прогноз заполнения: ${
                growth.stale || growth.days_left == null ? 'нет данных' : growth.days_left + ' дн.'
              }`
              : 'Отчёт о росте ещё не поступал.'}
          </p>
          {growth?.stale ? (
            <p className="mt-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
              Отчёт о росте устарел — данные ниже могут быть неполными.
            </p>
          ) : null}
          <div className="mt-3 flex items-center gap-1.5 text-xs text-slate-500">
            <svg viewBox="0 0 10 10" className="h-2.5 w-2.5" aria-hidden="true">
              <circle cx="5" cy="5" r="4.5" fill={COLORS.brand} />
            </svg>
            Занято базой и файлами
          </div>
          <div className="mt-2">
            {growthRows.length ? (
              <AreaChart
                series={growthSeries}
                from={growthFrom}
                to={growthTo}
                height={185}
                formatY={(value) => formatBytes(value)}
                formatX={(t) => formatShortDate(t)}
                ariaLabel="Рост занятого места в хранилище"
              />
            ) : (
              <div className="flex h-44 items-center justify-center rounded-xl border border-dashed border-slate-200 bg-slate-50/60 text-sm text-slate-500">
                Суточных замеров пока нет
              </div>
            )}
          </div>
          {growthRows.length > 0 && growthRows.length < 2 ? (
            <p className="mt-1.5 text-xs text-slate-500">Для графика нужно минимум два суточных замера, показан доступный.</p>
          ) : null}
          {growthRows.length ? (
            <details className="group mt-4 rounded-xl border border-slate-200 bg-slate-50/40">
              <summary className="flex cursor-pointer items-center justify-between gap-2 px-3.5 py-2.5 text-sm font-medium text-slate-600 hover:text-slate-900">
                <span className="flex items-center gap-2">
                  <Icon name="chevronRight" className="h-4 w-4 transition-transform group-open:rotate-90" />
                  Таблица замеров
                </span>
                <span className="badge-slate">{growthRows.length}</span>
              </summary>
              <div className="overflow-x-auto border-t border-slate-200">
                <table className="w-full min-w-[540px] text-left text-xs">
                  <thead className="bg-slate-50 text-slate-500">
                    <tr>
                      <th className="px-3 py-2 font-medium">Замер</th>
                      <th className="px-3 py-2 font-medium">PostgreSQL</th>
                      <th className="px-3 py-2 font-medium">Данные API</th>
                      <th className="px-3 py-2 font-medium">Свободно</th>
                      <th className="px-3 py-2 font-medium">Память</th>
                      <th className="px-3 py-2 font-medium">CPU</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[...growthRows].reverse().map((row) => (
                      <tr key={row.timestamp} className="border-t border-slate-100 text-slate-600">
                        <td className="whitespace-nowrap px-3 py-2">{formatDateTime(row.timestamp)}</td>
                        <td className="whitespace-nowrap px-3 py-2">{formatBytes(row.pg)}</td>
                        <td className="whitespace-nowrap px-3 py-2">{formatBytes(row.data)}</td>
                        <td className="whitespace-nowrap px-3 py-2">{formatBytes(row.free)}</td>
                        <td className="whitespace-nowrap px-3 py-2">{formatBytes(row.ram)}</td>
                        <td className="whitespace-nowrap px-3 py-2">{row.cpu != null ? formatPercent(row.cpu) : '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          ) : null}
        </section>

        <section className="card min-w-0 p-5 sm:p-6">
          <h2 className="text-base font-semibold text-slate-900">Фоновые задачи</h2>
          <p className="mt-1 text-xs text-slate-500">
            Выполняются на сервере по расписанию; из интерфейса не запускаются.
          </p>
          <div className="mt-4 space-y-2.5">
            <BackgroundTasks status={status} />
          </div>
        </section>
      </div>

      <section className="card p-5 sm:p-6">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-base font-semibold text-slate-900">Структура хранилища</h2>
          <span className="text-xs text-slate-500">Только количество, без названий и содержимого</span>
        </div>
        {status.records_by_kind == null ? (
          <p className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-900">
            Сводка по разделам сейчас недоступна.
          </p>
        ) : (
          <>
            <div className="mt-4 space-y-3">
              {structure.map((row) => {
                const share = Math.round((row.count / maxStructure) * 100);
                return (
                  <div key={row.label} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1">
                    <span className="truncate text-sm text-slate-700">{row.label}</span>
                    <span className="text-sm font-semibold tabular-nums text-slate-900">{row.count}</span>
                    <div className="col-span-2">
                      <svg viewBox="0 0 100 6" preserveAspectRatio="none" className="h-1.5 w-full overflow-hidden rounded-full" aria-hidden="true">
                        <rect x="0" y="0" width="100" height="6" rx="3" fill="#e2e8f0" />
                        <rect x="0" y="0" width={Math.max(0, share)} height="6" rx="3" fill={COLORS.brand} />
                      </svg>
                    </div>
                  </div>
                );
              })}
            </div>
            <p className="mt-4 text-xs text-slate-500">
              Живых записей: {totalRecords}{status.records_truncated ? ' · показаны первые 200 категорий' : ''}
            </p>
            <div className="mt-5 border-t border-slate-100 pt-4">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <p className="text-sm font-medium text-slate-800">Объём вложений</p>
                  <p className="mt-0.5 text-xs leading-5 text-slate-500">
                    Сверяет файлы по всем видимым версиям записей. Подсчёт не изменяет данные.
                  </p>
                </div>
                <button type="button" className="btn-secondary shrink-0 self-start sm:self-center" onClick={scanStorage} disabled={storageLoading}>
                  <Icon name={storageLoading ? 'spinner' : 'listCheck'} className="h-4 w-4" />
                  {storageLoading ? 'Считаем…' : 'Посчитать вложения'}
                </button>
              </div>
              {storageError ? (
                <p role="alert" className="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-900">
                  {storageError}
                </p>
              ) : null}
              {storage ? (
                <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                  <div className="rounded-xl border border-slate-200 bg-slate-50/60 px-3.5 py-3">
                    <p className="text-xs text-slate-500">Текущие версии</p>
                    <p className="mt-1 text-sm font-semibold text-slate-900">{formatBytes(storage.current_bytes)}</p>
                  </div>
                  <div className="rounded-xl border border-slate-200 bg-slate-50/60 px-3.5 py-3">
                    <p className="text-xs text-slate-500">Только в истории</p>
                    <p className="mt-1 text-sm font-semibold text-slate-900">{formatBytes(storage.history_bytes)}</p>
                  </div>
                  <div className="rounded-xl border border-slate-200 bg-slate-50/60 px-3.5 py-3">
                    <p className="text-xs text-slate-500">Без видимых ссылок</p>
                    <p className="mt-1 text-sm font-semibold text-slate-900">{formatBytes(storage.unlinked_bytes)}</p>
                  </div>
                  <div className="rounded-xl border border-slate-200 bg-slate-50/60 px-3.5 py-3">
                    <p className="text-xs text-slate-500">Файлов на диске</p>
                    <p className="mt-1 text-sm font-semibold text-slate-900">
                      {storage.files}
                      {storage.missing ? <span className="ml-1.5 text-xs font-medium text-amber-700">не хватает: {storage.missing}</span> : null}
                    </p>
                  </div>
                </div>
              ) : null}
            </div>
          </>
        )}
      </section>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        <section className="card min-w-0 p-5 sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold text-slate-900">Ключи доступа</h2>
              <p className="mt-0.5 text-xs text-slate-500">Отзыв необратим: клиенты с этим ключом потеряют доступ.</p>
            </div>
            <button type="button" className="btn-secondary btn-sm" onClick={() => navigate({ page: 'access' })}>
              Все доступы
              <Icon name="chevronRight" className="h-3.5 w-3.5" />
            </button>
          </div>
          <div className="mt-4">
            <TokenManager
              api={api}
              tokens={tokens}
              loading={false}
              error={tokensError}
              onReload={loadTokens}
              compact
            />
          </div>
        </section>

        <section className="card min-w-0 p-5 sm:p-6">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-base font-semibold text-slate-900">События сервера</h2>
            <span className="text-xs text-slate-500">Последние {events.length}</span>
          </div>
          <div className="mt-3 flex flex-wrap gap-1.5" role="group" aria-label="Фильтр событий">
            {([
              ['all', 'Все', eventCounts.all],
              ['important', 'Важные', eventCounts.important],
              ['bad', 'Ошибки', eventCounts.bad],
            ] as const).map(([key, label, count]) => (
              <button
                key={key}
                type="button"
                className={`rounded-full px-3 py-1.5 text-xs font-semibold transition-colors ${
                  eventFilter === key
                    ? 'bg-slate-900 text-white'
                    : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                }`}
                aria-pressed={eventFilter === key}
                onClick={() => setEventFilter(key)}
              >
                {label} · {count}
              </button>
            ))}
          </div>
          <div
            className="mt-3 max-h-[27rem] space-y-2 overflow-y-auto rounded-xl pr-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500"
            tabIndex={0}
            aria-label="Список событий сервера"
          >
            {shownEvents.length ? shownEvents.map((row, index) => (
              <div key={`${row.ts}-${row.kind}-${index}`} className="flex items-start gap-3 rounded-xl border border-slate-200 bg-white p-3">
                <span className={
                  row.level === 'bad' ? 'badge-red shrink-0' : row.level === 'warn' ? 'badge-amber shrink-0' : 'badge-blue shrink-0'
                }>
                  {row.level === 'bad' ? 'Ошибка' : row.level === 'warn' ? 'Внимание' : 'Событие'}
                </span>
                <div className="min-w-0">
                  <p className="text-sm font-medium text-slate-800">{row.label}</p>
                  <p className="mt-0.5 text-xs leading-5 text-slate-500">
                    {formatDateTime(row.ts)} · {row.component}
                    {row.code ? ` · HTTP ${row.code}` : ''}
                    {row.code ? ` · ${row.ms} мс` : ''}
                  </p>
                </div>
              </div>
            )) : (
              <p className="rounded-xl border border-dashed border-slate-200 px-4 py-8 text-center text-sm text-slate-500">
                {status.events == null
                  ? 'Журнал событий недоступен.'
                  : events.length
                    ? 'Событий выбранной важности нет.'
                    : 'Событий пока нет.'}
              </p>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}

function BackgroundTasks({ status }: { status: StatusData }) {
  const watchdog: WatchdogReport | null = status.watchdog || null;
  const integrity: IntegrityReport | null = status.integrity || null;
  const growth: GrowthReport | null = status.growth || null;

  const watchdogLevel = !watchdog || watchdog.stale
    ? 'warn'
    : watchdog.state === 'ok' ? 'ok' : watchdog.state === 'critical' ? 'bad' : 'warn';
  const watchdogLabel = watchdogLevel === 'ok' ? 'В норме' : watchdogLevel === 'warn' ? 'Внимание' : 'Сбой';
  const watchdogDetail = !watchdog
    ? 'Отчёт ещё не поступал.'
    : `${watchdog.stale ? 'Отчёт устарел (' + relativeTime(watchdog.timestamp) + '). ' : 'Обновлён ' + relativeTime(watchdog.timestamp) + '. '}`
      + `Перезапусков за 30 дней: ${watchdog.restarts_30d ?? '—'} · сертификат: ${watchdog.cert_days == null ? '—' : watchdog.cert_days + ' дн.'}`
      + (watchdog.issues?.length ? ` · Замечания: ${watchdog.issues.map(eventLabel).join(', ')}.` : '');

  const integrityFailed = !!(integrity && (integrity.last_failed || integrity.missing || integrity.corrupt || integrity.errors || integrity.db_errors));
  const integrityLevel = !integrity || integrity.stale ? 'warn' : integrityFailed ? 'bad' : 'ok';
  const integrityLabel = integrityLevel === 'ok' ? 'В норме' : integrityLevel === 'warn' ? 'Внимание' : 'Сбой';
  const integrityDetail = !integrity || integrity.stale
    ? 'Свежего отчёта проверки нет.'
    : `Проверено ${integrity.checked} из ${integrity.total} · отсутствуют ${integrity.missing} · повреждены ${integrity.corrupt} · ошибок ${integrity.errors}`
      + ` · последний полный обход: ${integrity.last_complete ? formatDateTime(integrity.last_complete) : 'не завершён'}`
      + ` · без ссылок: ${formatBytes(integrity.unlinked_bytes)}`;

  const growthLevel = !growth || growth.stale ? 'warn' : (growth.days_left != null && growth.days_left < 30) ? 'warn' : 'ok';
  const growthLabel = growthLevel === 'ok' ? 'В норме' : 'Внимание';
  const growthDetail = !growth
    ? 'Отчёт ещё не поступал.'
    : (growth.stale ? 'Отчёт устарел. ' : 'Обновлён ' + relativeTime(growth.timestamp) + '. ')
      + `За сутки: ${signedBytes(growth.daily)} · за 30 дней: ${signedBytes(growth.monthly)} · до заполнения: ${
        growth.stale || growth.days_left == null ? 'нет прогноза' : growth.days_left + ' дн.'
      }`;

  return (
    <>
      <TaskRow icon="shield" title="Наблюдатель" level={watchdogLevel} label={watchdogLabel} detail={watchdogDetail} />
      <TaskRow icon="listCheck" title="Целостность вложений" level={integrityLevel} label={integrityLabel} detail={integrityDetail} />
      <TaskRow icon="trend" title="Прогноз роста" level={growthLevel} label={growthLabel} detail={growthDetail} />
    </>
  );
}
