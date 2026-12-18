import { useEffect, useState } from 'react';
import type { LibraryItem } from '../types';
import { useApi } from '../context';
import { Icon } from '../components/Icon';
import { FieldsBlock } from '../components/FieldList';
import { AttachmentActions, AttachmentRow } from '../components/Attachments';
import { formatBytes, monthName } from '../lib/format';

type RecordDetailPageProps = {
  refId: string;
  type?: string;
  navigate: (patch: { page: 'records'; type?: string; record?: string; q?: string }, opts?: { replace?: boolean }) => void;
};

function DetailSkeleton() {
  return (
    <div className="space-y-5" aria-busy="true" aria-label="Загрузка карточки">
      <div className="h-9 w-36 animate-pulse rounded-xl bg-slate-200/70" />
      <div className="card p-6">
        <div className="h-6 w-28 animate-pulse rounded-full bg-slate-100" />
        <div className="mt-4 h-8 w-2/3 animate-pulse rounded-lg bg-slate-100" />
        <div className="mt-4 space-y-2">
          <div className="h-4 w-full animate-pulse rounded bg-slate-100" />
          <div className="h-4 w-4/5 animate-pulse rounded bg-slate-100" />
        </div>
        <div className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-3">
          {Array.from({ length: 3 }).map((_, index) => (
            <div key={index} className="h-20 animate-pulse rounded-xl bg-slate-100" />
          ))}
        </div>
      </div>
      <div className="card p-6">
        <div className="h-6 w-48 animate-pulse rounded bg-slate-100" />
        <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-2">
          {Array.from({ length: 6 }).map((_, index) => (
            <div key={index} className="h-10 animate-pulse rounded-lg bg-slate-100" />
          ))}
        </div>
      </div>
    </div>
  );
}

function StatTile({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50/60 px-4 py-3">
      <p className="text-xs font-medium text-slate-500">{label}</p>
      <p className="mt-1 break-words text-sm font-semibold text-slate-900">{value}</p>
    </div>
  );
}

export function RecordDetailPage({ refId, type, navigate }: RecordDetailPageProps) {
  const api = useApi();
  const [item, setItem] = useState<LibraryItem | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    setItem(null);
    api.get<{ item: LibraryItem }>(`/v3/ui/record/${encodeURIComponent(refId)}`, { signal: controller.signal })
      .then((response) => {
        if (controller.signal.aborted) return;
        setItem(response.item);
        document.title = `${response.item.title} · WorldStore`;
      })
      .catch((err) => {
        if (controller.signal.aborted || err?.name === 'AbortError') return;
        setError(err?.status === 404
          ? 'Запись не найдена или недоступна для вашего ключа.'
          : err?.message || 'Не удалось загрузить карточку.');
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => {
      controller.abort();
      document.title = 'WorldStore · Хранилище';
    };
  }, [api, refId]);

  function goBack() {
    const state = window.history.state as { inApp?: boolean } | null;
    if (state?.inApp) {
      window.history.back();
      return;
    }
    navigate({ page: 'records', record: undefined, type: type || item?.type }, { replace: true });
  }

  if (loading) return <DetailSkeleton />;

  if (error || !item) {
    return (
      <div className="space-y-5">
        <button type="button" className="btn-ghost -ml-2" onClick={goBack}>
          <Icon name="back" className="h-4 w-4" />
          К списку
        </button>
        <div className="card flex flex-col items-center px-5 py-14 text-center" role="alert">
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-amber-50 text-amber-700">
            <Icon name="alert" className="h-6 w-6" />
          </div>
          <h1 className="mt-4 text-lg font-semibold text-slate-900">Карточка недоступна</h1>
          <p className="mt-1.5 max-w-md text-sm leading-6 text-slate-500">
            {error || 'Запись не найдена или недоступна.'}
          </p>
          <button type="button" className="btn-secondary mt-5" onClick={goBack}>
            <Icon name="back" className="h-4 w-4" />
            Вернуться к записям
          </button>
        </div>
      </div>
    );
  }

  const badge = item.layout === 'document'
    ? item.doc_type_label || 'Документ'
    : item.sectionTitle;

  return (
    <article className="space-y-5">
      <div className="flex items-center justify-between gap-3">
        <button type="button" className="btn-ghost -ml-2" onClick={goBack}>
          <Icon name="back" className="h-4 w-4" />
          К списку
        </button>
        <span className="text-xs font-medium text-slate-500">{item.sectionTitle}</span>
      </div>

      <header className="card p-5 sm:p-6">
        <span className={item.layout === 'bank' ? 'badge-blue' : 'badge-brand'}>{badge}</span>
        <h1 className="mt-3 break-words text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
          {item.title}
        </h1>
        {item.description ? (
          <p className="mt-2.5 max-w-3xl text-sm leading-6 text-slate-600 sm:text-base">{item.description}</p>
        ) : null}

        {item.layout === 'document' ? (
          <div className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-3">
            <StatTile label="Вид документа" value={item.doc_type_label || 'Документ'} />
            <StatTile label="Страниц" value={item.page_count != null ? String(item.page_count) : '—'} />
            <StatTile label="Вложений" value={String(item.attachments.length)} />
          </div>
        ) : null}
        {item.layout === 'bank' ? (
          <div className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-3">
            <StatTile label="Банк" value={item.bank || '—'} />
            <StatTile label="Год" value={item.year != null ? String(item.year) : '—'} />
            <StatTile label="Файлов" value={String(item.file_count ?? item.attachments.length)} />
          </div>
        ) : null}
      </header>

      {item.layout === 'document' && item.notes ? (
        <div className="flex gap-3 rounded-2xl border border-amber-200/80 bg-amber-50/70 px-4 py-3.5 text-sm leading-6 text-amber-900">
          <Icon name="info" className="mt-0.5 h-4 w-4 shrink-0" />
          <div>
            <p className="font-semibold">Примечание</p>
            <p className="mt-0.5 whitespace-pre-line">{item.notes}</p>
          </div>
        </div>
      ) : null}

      {item.layout === 'document' ? (
        <>
          <section className="card p-5 sm:p-6">
            <h2 className="text-base font-semibold text-slate-900">Сведения из документа</h2>
            <div className="mt-4">
              <FieldsBlock fields={item.fields || {}} />
            </div>
          </section>
          <AttachmentsCard api={api} attachments={item.attachments} at={item.at} />
        </>
      ) : null}

      {item.layout === 'bank' ? (
        <section className="card p-5 sm:p-6">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-base font-semibold text-slate-900">Месячные выгрузки</h2>
            <span className="text-xs text-slate-500">Файлов: {item.file_count ?? item.attachments.length}</span>
          </div>
          {item.attachments.length ? (
            <div className="mt-4 space-y-2.5">
              {item.attachments.map((attachment) => {
                const month = monthName(attachment.month);
                const label = month
                  ? `${month}${item.year ? ' ' + item.year : ''}`
                  : attachment.title;
                const isImage = ['png', 'jpg', 'jpeg', 'gif', 'webp'].includes(
                  attachment.title.slice(attachment.title.lastIndexOf('.') + 1).toLowerCase(),
                );
                return (
                  <div
                    key={attachment.id}
                    className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-slate-50/50 p-3.5 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="flex min-w-0 items-center gap-3">
                      <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-white text-sky-700 ring-1 ring-slate-200">
                        <Icon name={isImage ? 'image' : 'file'} className="h-5 w-5" />
                      </div>
                      <div className="min-w-0">
                        <p className="text-sm font-semibold text-slate-800">{label}</p>
                        <p className="break-words text-xs text-slate-500">
                          {attachment.title}
                          {attachment.bytes != null ? ` · ${formatBytes(attachment.bytes)}` : ''}
                        </p>
                      </div>
                    </div>
                    <AttachmentActions api={api} attachment={attachment} at={item.at} />
                  </div>
                );
              })}
            </div>
          ) : (
            <p className="mt-4 text-sm text-slate-500">Файлы выгрузки ещё не прикреплены.</p>
          )}
        </section>
      ) : null}

      {item.layout === 'generic' ? (
        <>
          <section className="card p-5 sm:p-6">
            <h2 className="text-base font-semibold text-slate-900">Сведения</h2>
            <div className="mt-4">
              <FieldsBlock fields={item.fields || {}} />
            </div>
          </section>
          {item.attachments.length ? (
            <AttachmentsCard api={api} attachments={item.attachments} at={item.at} />
          ) : null}
        </>
      ) : null}
    </article>
  );
}

function AttachmentsCard({
  api,
  attachments,
  at,
}: {
  api: ReturnType<typeof useApi>;
  attachments: LibraryItem['attachments'];
  at: number;
}) {
  return (
    <section className="card p-5 sm:p-6">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-base font-semibold text-slate-900">Вложения</h2>
        <span className="text-xs text-slate-500">{attachments.length}</span>
      </div>
      {attachments.length ? (
        <div className="mt-4 space-y-2.5">
          {attachments.map((attachment) => (
            <AttachmentRow key={attachment.id} api={api} attachment={attachment} at={at} />
          ))}
        </div>
      ) : (
        <p className="mt-4 text-sm text-slate-500">Вложений нет.</p>
      )}
    </section>
  );
}
