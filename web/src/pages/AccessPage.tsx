import { useCallback, useEffect, useState } from 'react';
import type { TokenInfo } from '../types';
import { useApi } from '../context';
import { Icon } from '../components/Icon';
import { TokenManager } from '../components/TokenList';

export function AccessPage() {
  const api = useApi();
  const [tokens, setTokens] = useState<TokenInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setError('');
    try {
      const list = await api.get<TokenInfo[]>('/v3/tokens');
      setTokens(list);
    } catch (err) {
      setError((err as Error)?.message || 'Не удалось загрузить список ключей.');
    } finally {
      setLoading(false);
    }
  }, [api]);

  useEffect(() => {
    setLoading(true);
    load();
  }, [load]);

  const isExpired = (token: TokenInfo) => !token.revoked_at && !!token.expires_at
    && Number.isFinite(Date.parse(token.expires_at)) && Date.parse(token.expires_at) <= Date.now();
  const activeCount = tokens.filter((token) => !token.revoked_at && !isExpired(token)).length;
  const expiredCount = tokens.filter(isExpired).length;
  const revokedCount = tokens.filter((token) => !!token.revoked_at).length;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">Доступы</h1>
          <p className="mt-1.5 max-w-2xl text-sm leading-6 text-slate-500">
            Ключи и коннекторы, через которые приложения и помощники обращаются к хранилищу.
          </p>
        </div>
        <button type="button" className="btn-secondary shrink-0 self-start" onClick={() => { setLoading(true); load(); }} disabled={loading}>
          <Icon name={loading ? 'spinner' : 'refresh'} className="h-4 w-4" />
          Обновить
        </button>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className="card flex items-center gap-3 p-4">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-50 text-emerald-700">
            <Icon name="checkCircle" className="h-5 w-5" />
          </div>
          <div>
            <p className="text-xs text-slate-500">Активные</p>
            <p className="text-xl font-bold tabular-nums text-slate-900">{activeCount}</p>
          </div>
        </div>
        <div className="card flex items-center gap-3 p-4">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-amber-50 text-amber-700">
            <Icon name="clock" className="h-5 w-5" />
          </div>
          <div>
            <p className="text-xs text-slate-500">Истёкшие</p>
            <p className="text-xl font-bold tabular-nums text-slate-900">{expiredCount}</p>
          </div>
        </div>
        <div className="card flex items-center gap-3 p-4">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-slate-100 text-slate-500">
            <Icon name="ban" className="h-5 w-5" />
          </div>
          <div>
            <p className="text-xs text-slate-500">Отозванные</p>
            <p className="text-xl font-bold tabular-nums text-slate-900">{revokedCount}</p>
          </div>
        </div>
        <div className="card flex items-center gap-3 p-4">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-brand-50 text-brand-700">
            <Icon name="shield" className="h-5 w-5" />
          </div>
          <div>
            <p className="text-xs text-slate-500">Ключ владельца</p>
            <p className="text-sm font-semibold text-slate-800">На устройстве</p>
          </div>
        </div>
      </div>

      <div className="flex items-start gap-3 rounded-2xl border border-sky-200/80 bg-sky-50/70 px-4 py-3.5 text-sm leading-6 text-sky-900">
        <Icon name="info" className="mt-0.5 h-4 w-4 shrink-0" />
        <p>
          Один ключ обслуживает один коннектор или приложение. Отзыв действует сразу: подключённый клиент больше не
          сможет читать и записывать данные. Секреты ключей хранятся только на устройствах клиентов и здесь не
          показываются.
        </p>
      </div>

      <section className="card p-5 sm:p-6">
        <div className="mb-4 flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-base font-semibold text-slate-900">Ключи и коннекторы</h2>
          <span className="text-xs text-slate-500">Всего: {tokens.length}</span>
        </div>
        <TokenManager api={api} tokens={tokens} loading={loading} error={error} onReload={load} />
      </section>
    </div>
  );
}
