import { useState } from 'react';
import type { ApiClient } from '../api';
import type { TokenInfo } from '../types';
import { formatDate, formatDateTime } from '../lib/format';
import { scopeList } from '../lib/labels';
import { Icon } from './Icon';
import { ConfirmDialog } from './Modal';

type TokenManagerProps = {
  api: ApiClient;
  tokens: TokenInfo[];
  loading?: boolean;
  error?: string;
  onReload: () => Promise<void> | void;
  compact?: boolean;
};

function isExpired(token: TokenInfo): boolean {
  if (!token.expires_at) return false;
  const time = Date.parse(token.expires_at);
  return Number.isFinite(time) && time <= Date.now();
}

function tokenStatus(token: TokenInfo): { label: string; className: string } {
  if (token.revoked_at) return { label: 'Отозван', className: 'badge-slate' };
  if (isExpired(token)) return { label: 'Истёк', className: 'badge-amber' };
  return { label: 'Активен', className: 'badge-green' };
}

function Scopes({ token }: { token: TokenInfo }) {
  return (
    <div className="flex flex-wrap gap-1.5">
      <span className="inline-flex items-center gap-1.5 rounded-lg bg-slate-100 px-2.5 py-1 text-xs text-slate-600">
        <span className="font-medium text-slate-500">Чтение:</span>
        {scopeList(token.read)}
      </span>
      <span className="inline-flex items-center gap-1.5 rounded-lg bg-slate-100 px-2.5 py-1 text-xs text-slate-600">
        <span className="font-medium text-slate-500">Запись:</span>
        {token.write.length ? scopeList(token.write) : 'только чтение'}
      </span>
      {token.ids ? (
        <span className="inline-flex items-center gap-1.5 rounded-lg bg-slate-100 px-2.5 py-1 text-xs text-slate-600">
          Выбранные записи: {token.ids.length}
        </span>
      ) : null}
    </div>
  );
}

function TokenRow({
  token,
  compact,
  onRevoke,
}: {
  token: TokenInfo;
  compact?: boolean;
  onRevoke?: (token: TokenInfo) => void;
}) {
  const status = tokenStatus(token);
  const dates: string[] = [];
  if (token.created_at) dates.push(`Создан: ${formatDate(token.created_at)}`);
  if (token.revoked_at) dates.push(`Отозван: ${formatDateTime(token.revoked_at)}`);
  else if (isExpired(token)) dates.push(`Истёк: ${formatDateTime(token.expires_at)}`);
  else if (token.expires_at) dates.push(`Действует до: ${formatDateTime(token.expires_at)}`);
  else dates.push('Бессрочно');

  return (
    <div className={`flex flex-col gap-3 rounded-xl border border-slate-200 bg-white ${compact ? 'p-3.5' : 'p-4'} sm:flex-row sm:items-center sm:justify-between`}>
      <div className="min-w-0 space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="break-words text-sm font-semibold text-slate-900">{token.name || 'Без имени'}</span>
          <span className={status.className}>{status.label}</span>
        </div>
        <Scopes token={token} />
        <p className="text-xs text-slate-500">{dates.join(' · ')}</p>
      </div>
      {onRevoke ? (
        <button
          type="button"
          className="btn-danger btn-sm shrink-0 self-start sm:self-center"
          onClick={() => onRevoke(token)}
        >
          <Icon name="ban" className="h-3.5 w-3.5" />
          Отозвать
        </button>
      ) : null}
    </div>
  );
}

export function TokenManager({ api, tokens, loading, error, onReload, compact }: TokenManagerProps) {
  const [pending, setPending] = useState<TokenInfo | null>(null);
  const [revoking, setRevoking] = useState(false);
  const [modalError, setModalError] = useState('');
  const [notice, setNotice] = useState('');

  const notRevoked = tokens.filter((token) => !token.revoked_at);
  const active = notRevoked.filter((token) => !isExpired(token));
  const expired = notRevoked.filter((token) => isExpired(token));
  const revoked = tokens.filter((token) => !!token.revoked_at);

  async function confirmRevoke() {
    if (!pending) return;
    setRevoking(true);
    setModalError('');
    try {
      try {
        await api.del(`/v3/tokens/${encodeURIComponent(pending.digest)}`);
      } catch (err) {
        if (!(err && typeof err === 'object' && 'status' in err && (err as { status: number }).status === 404)) {
          throw err;
        }
      }
      const name = pending.name || 'Без имени';
      setPending(null);
      setNotice(`Ключ «${name}» отозван. Доступ с ним больше не работает.`);
      await onReload();
    } catch (err) {
      setModalError(
        (err as Error)?.message || 'Не удалось отозвать ключ. Проверьте соединение и попробуйте ещё раз.',
      );
    } finally {
      setRevoking(false);
    }
  }

  return (
    <div className="space-y-4">
      {notice ? (
        <div role="status" className="flex items-start gap-2.5 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-800">
          <Icon name="checkCircle" className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{notice}</span>
        </div>
      ) : null}
      {error ? (
        <div role="alert" className="flex items-start gap-2.5 rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-700">
          <Icon name="alert" className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      ) : null}
      {loading && !tokens.length ? (
        <div className="space-y-2.5" aria-busy="true" aria-label="Загрузка ключей">
          {Array.from({ length: 2 }).map((_, index) => (
            <div key={index} className="h-24 animate-pulse rounded-xl bg-slate-100" />
          ))}
        </div>
      ) : null}
      {!loading && !error && !tokens.length ? (
        <p className="rounded-xl border border-dashed border-slate-200 px-4 py-6 text-center text-sm text-slate-500">
          Выпущенных ключей и коннекторов пока нет.
        </p>
      ) : null}
      {active.length ? (
        <div className="space-y-2.5">
          {active.map((token) => (
            <TokenRow
              key={token.digest}
              token={token}
              compact={compact}
              onRevoke={(item) => {
                setModalError('');
                setPending(item);
              }}
            />
          ))}
        </div>
      ) : null}
      {expired.length ? (
        <div className="space-y-2.5">
          <p className="section-label pt-1">Истёкшие ключи</p>
          {expired.map((token) => (
            <TokenRow
              key={token.digest}
              token={token}
              compact={compact}
              onRevoke={(item) => {
                setModalError('');
                setPending(item);
              }}
            />
          ))}
        </div>
      ) : null}
      {notRevoked.length === 0 && tokens.length > 0 ? (
        <p className="text-sm text-slate-500">Активных ключей нет.</p>
      ) : null}
      {revoked.length ? (
        <details className="group rounded-xl border border-slate-200 bg-slate-50/50">
          <summary className="flex cursor-pointer items-center justify-between gap-2 px-4 py-3 text-sm font-medium text-slate-600 hover:text-slate-900">
            <span className="flex items-center gap-2">
              <Icon name="chevronRight" className="h-4 w-4 transition-transform group-open:rotate-90" />
              Отозванные ключи
            </span>
            <span className="badge-slate">{revoked.length}</span>
          </summary>
          <div className="space-y-2.5 border-t border-slate-200 p-3.5">
            {revoked.map((token) => (
              <TokenRow key={token.digest} token={token} compact={compact} />
            ))}
          </div>
        </details>
      ) : null}

      <ConfirmDialog
        open={pending != null}
        title="Отозвать ключ?"
        confirmLabel="Отозвать навсегда"
        cancelLabel="Оставить ключ"
        busy={revoking}
        error={modalError}
        onConfirm={confirmRevoke}
        onCancel={() => {
          if (!revoking) {
            setPending(null);
            setModalError('');
          }
        }}
      >
        <p>
          Ключ <strong className="font-semibold text-slate-900">«{pending?.name || 'Без имени'}»</strong> перестанет
          работать сразу и навсегда.
        </p>
        <p>
          Клиенты и коннекторы, которые используют этот ключ, потеряют доступ к хранилищу. Отменить отзыв нельзя —
          для восстановления доступа потребуется выпустить новый ключ.
        </p>
      </ConfirmDialog>
    </div>
  );
}
