import { useEffect, useMemo, useState, type FormEvent } from 'react';
import type { LibraryItem, RecordsResponse, Section } from '../types';
import { useApi } from '../context';
import { Icon } from '../components/Icon';
import { RecordDetailPage } from './RecordDetailPage';

export type RecordsLocation = {
  page: 'records';
  type?: string;
  record?: string;
  q?: string;
};

type RecordsPageProps = {
  loc: RecordsLocation;
  sections: Section[];
  onSections: (sections: Section[]) => void;
  navigate: (patch: { page: 'records'; type?: string; record?: string; q?: string }, opts?: { replace?: boolean }) => void;
};

function itemMeta(item: LibraryItem): string[] {
  if (item.layout === 'document') {
    const parts: string[] = [];
    if (item.page_count != null) parts.push(`Страниц: ${item.page_count}`);
    if (item.attachments.length) parts.push(`Вложений: ${item.attachments.length}`);
    return parts;
  }
  if (item.layout === 'bank') {
    return [`Файлов: ${item.file_count ?? item.attachments.length}`];
  }
  if (item.attachments.length) return [`Вложений: ${item.attachments.length}`];
  return [];
}

function RecordCard({
  item,
  q,
  onOpen,
}: {
  item: LibraryItem;
  q?: string;
  onOpen: (item: LibraryItem) => void;
}) {
  const params = new URLSearchParams({ page: 'records', type: item.type, record: item.ref });
  if (q) params.set('q', q);
  const href = '/?' + params.toString();
  const icon = item.layout === 'bank' ? 'bank' : item.layout === 'document' ? 'file' : 'records';
  const badge = item.layout === 'document'
    ? item.doc_type_label || 'Документ'
    : item.layout === 'bank'
      ? item.sectionTitle
      : item.sectionTitle;
  const description = item.layout === 'document'
    ? item.summary || item.description
    : item.layout === 'bank'
      ? item.description
      : item.description;
  const meta = itemMeta(item);

  return (
    <a
      href={href}
      className="group flex h-full min-w-0 flex-col rounded-2xl border border-slate-200/90 bg-white p-5 shadow-card transition duration-150 hover:-translate-y-0.5 hover:border-brand-200 hover:shadow-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500 focus-visible:ring-offset-2"
      onClick={(event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
        event.preventDefault();
        onOpen(item);
      }}
    >
      <div className="flex min-w-0 items-start justify-between gap-3">
        <div className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-xl ${
          item.layout === 'bank' ? 'bg-sky-50 text-sky-700' : 'bg-brand-50 text-brand-700'
        }`}>
          <Icon name={icon} className="h-5 w-5" />
        </div>
        <span
          className={(item.layout === 'bank' ? 'badge-blue ' : 'badge-brand ') + 'min-w-0 max-w-[65%] truncate'}
          title={badge}
        >
          {badge}
        </span>
      </div>
      <h3 className="mt-4 break-words text-base font-semibold leading-6 text-slate-900 transition-colors group-hover:text-brand-700">
        {item.title}
      </h3>
      {item.layout === 'bank' && (item.bank || item.year) ? (
        <p className="mt-1.5 text-sm font-medium text-slate-700">
          {[item.bank, item.year ? `${item.year} год` : null].filter(Boolean).join(' · ')}
        </p>
      ) : null}
      {description ? (
        <p className="mt-2 line-clamp-3 text-sm leading-6 text-slate-500">{description}</p>
      ) : null}
      <div className="mt-auto flex items-center justify-between gap-3 border-t border-slate-100 pt-4 text-xs text-slate-500">
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
          {meta.map((text) => <span key={text}>{text}</span>)}
          {!meta.length ? <span>{item.sectionTitle}</span> : null}
        </span>
        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-slate-50 text-slate-500 transition-colors group-hover:bg-brand-50 group-hover:text-brand-700">
          <Icon name="chevronRight" className="h-4 w-4" />
        </span>
      </div>
    </a>
  );
}

function CardSkeleton() {
  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-card" aria-hidden="true">
      <div className="flex items-start justify-between gap-3">
        <div className="h-11 w-11 animate-pulse rounded-xl bg-slate-100" />
        <div className="h-6 w-24 animate-pulse rounded-full bg-slate-100" />
      </div>
      <div className="mt-4 h-5 w-4/5 animate-pulse rounded bg-slate-100" />
      <div className="mt-3 space-y-2">
        <div className="h-3.5 w-full animate-pulse rounded bg-slate-100" />
        <div className="h-3.5 w-11/12 animate-pulse rounded bg-slate-100" />
        <div className="h-3.5 w-2/3 animate-pulse rounded bg-slate-100" />
      </div>
      <div className="mt-5 h-3 w-1/3 animate-pulse rounded bg-slate-100" />
    </div>
  );
}

export function RecordsPage({ loc, sections, onSections, navigate }: RecordsPageProps) {
  const api = useApi();
  if (loc.record) {
    return <RecordDetailPage refId={loc.record} type={loc.type} navigate={navigate} />;
  }
  return <RecordsLibrary loc={loc} sections={sections} onSections={onSections} navigate={navigate} api={api} />;
}

function RecordsLibrary({
  loc,
  sections,
  onSections,
  navigate,
  api,
}: RecordsPageProps & { api: ReturnType<typeof useApi> }) {
  const type = loc.type;
  const q = (loc.q || '').trim();
  const [searchInput, setSearchInput] = useState(q);
  const [data, setData] = useState<RecordsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notFound, setNotFound] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    setSearchInput((previous) => (previous.trim() === q ? previous : q));
  }, [q]);

  useEffect(() => {
    const trimmed = searchInput.trim();
    if (trimmed === q) return;
    const timer = window.setTimeout(() => {
      navigate({ page: 'records', q: trimmed || undefined }, { replace: true });
    }, 350);
    return () => window.clearTimeout(timer);
  }, [searchInput, q]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    setNotFound(false);
    const params = new URLSearchParams();
    if (type) params.set('type', type);
    if (q) params.set('q', q);
    const path = '/v3/ui/records' + (params.size ? '?' + params.toString() : '');
    api.get<RecordsResponse>(path, { signal: controller.signal })
      .then((response) => {
        if (controller.signal.aborted) return;
        setData(response);
        onSections(response.sections);
      })
      .catch((err) => {
        if (controller.signal.aborted || err?.name === 'AbortError') return;
        if (err?.status === 404) {
          setNotFound(true);
          setError('Раздел не найден. Возможно, описание разделов изменилось.');
        } else {
          setError(err?.message || 'Не удалось загрузить записи. Попробуйте ещё раз.');
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [api, type, q, reloadKey]);

  const activeSection = useMemo(
    () => (data?.sections || sections).find((section) => section.key === type) || null,
    [data, sections, type],
  );
  const availableSections = data?.sections || sections;
  const items = data?.items || [];

  const heading = q
    ? 'Результаты поиска'
    : activeSection
      ? activeSection.title
      : 'Записи';
  const subtitle = q
    ? loading
      ? 'Ищем подходящие карточки…'
      : `По запросу «${q}» найдено: ${items.length}`
    : activeSection
      ? activeSection.description || 'Карточки выбранного раздела.'
      : 'Документы и сведения, описанные в онтологии хранилища.';

  function submitSearch(event: FormEvent) {
    event.preventDefault();
    navigate({ page: 'records', q: searchInput.trim() || undefined });
  }

  function openItem(item: LibraryItem) {
    navigate({ page: 'records', type: item.type, record: item.ref });
  }

  const grouped = !type && !q;
  const groupedSections = grouped
    ? availableSections.map((section) => ({
        section,
        records: items.filter((item) => item.sectionKey === section.key),
      }))
    : [];

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0">
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">{heading}</h1>
          <p className="mt-1.5 max-w-2xl text-sm leading-6 text-slate-500">{subtitle}</p>
        </div>
        <button
          type="button"
          className="btn-secondary shrink-0 self-start"
          onClick={() => setReloadKey((value) => value + 1)}
          disabled={loading}
        >
          <Icon name={loading ? 'spinner' : 'refresh'} className="h-4 w-4" />
          Обновить
        </button>
      </div>

      <form onSubmit={submitSearch} className="card p-3 sm:p-4" role="search">
        <div className="flex flex-col gap-2.5 md:flex-row">
          <label className="relative min-w-0 flex-1">
            <span className="sr-only">Поиск по записям</span>
            <span className="pointer-events-none absolute inset-y-0 left-0 flex items-center pl-3.5 text-slate-500">
              <Icon name="search" className="h-4 w-4" />
            </span>
            <input
              type="search"
              className="input pl-10 pr-10"
              value={searchInput}
              onChange={(event) => setSearchInput(event.target.value)}
              placeholder="Поиск по названиям, описаниям и полям"
              maxLength={512}
              aria-label="Поиск по записям"
            />
            {searchInput ? (
              <button
                type="button"
                className="absolute inset-y-0 right-0 flex items-center px-3 text-slate-500 hover:text-slate-600"
                onClick={() => {
                  setSearchInput('');
                  navigate({ page: 'records', q: undefined }, { replace: true });
                }}
                aria-label="Очистить поиск"
              >
                <Icon name="close" className="h-4 w-4" />
              </button>
            ) : null}
          </label>
          <div className="flex gap-2.5">
            <label className="min-w-0 flex-1 sm:min-w-52 md:flex-none">
              <span className="sr-only">Фильтр по разделу</span>
              <select
                className="input md:w-56"
                value={type || ''}
                onChange={(event) => navigate({
                  page: 'records',
                  type: event.target.value || undefined,
                  record: undefined,
                })}
                aria-label="Фильтр по разделу"
              >
                <option value="">Все разделы</option>
                {availableSections.map((section) => (
                  <option key={section.key} value={section.key}>
                    {section.title} · {section.count}
                  </option>
                ))}
              </select>
            </label>
            <button type="submit" className="btn-primary shrink-0 px-4 sm:px-5" aria-label="Найти">
              <Icon name="search" className="h-4 w-4" />
              <span className="hidden sm:inline">Найти</span>
            </button>
          </div>
        </div>
      </form>

      {error ? (
        <div className="card flex flex-col items-center px-5 py-12 text-center" role="alert">
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-red-50 text-red-600">
            <Icon name="alert" className="h-6 w-6" />
          </div>
          <h2 className="mt-4 text-lg font-semibold text-slate-900">Не удалось открыть записи</h2>
          <p className="mt-1.5 max-w-md text-sm leading-6 text-slate-500">{error}</p>
          <div className="mt-5 flex flex-wrap justify-center gap-2">
            {notFound ? (
              <button
                type="button"
                className="btn-primary"
                onClick={() => navigate({ page: 'records', type: undefined, q: undefined, record: undefined })}
              >
                <Icon name="records" className="h-4 w-4" />
                Показать все записи
              </button>
            ) : null}
            <button type="button" className="btn-secondary" onClick={() => setReloadKey((value) => value + 1)}>
              <Icon name="refresh" className="h-4 w-4" />
              Повторить
            </button>
          </div>
        </div>
      ) : loading && !data ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3" aria-busy="true" aria-label="Загрузка записей">
          {Array.from({ length: 6 }).map((_, index) => <CardSkeleton key={index} />)}
        </div>
      ) : grouped ? (
        groupedSections.length && items.length ? (
          <div className="space-y-8">
            {groupedSections.map(({ section, records }) => (
              <section key={section.key} aria-labelledby={'section-' + section.key}>
                <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
                  <div className="min-w-0">
                    <h2 id={'section-' + section.key} className="text-lg font-semibold tracking-tight text-slate-900">
                      {section.title}
                      <span className="ml-2 text-sm font-normal text-slate-500">{records.length}</span>
                    </h2>
                    {section.description ? (
                      <p className="mt-0.5 max-w-3xl text-sm leading-6 text-slate-500">{section.description}</p>
                    ) : null}
                  </div>
                </div>
                {records.length ? (
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
                    {records.map((item) => (
                      <RecordCard key={item.ref} item={item} onOpen={openItem} />
                    ))}
                  </div>
                ) : (
                  <div className="rounded-2xl border border-dashed border-slate-200 bg-white/60 px-4 py-8 text-center text-sm text-slate-500">
                    В этом разделе пока нет записей.
                  </div>
                )}
              </section>
            ))}
          </div>
        ) : (
          <EmptyState
            icon="inbox"
            title="Записей пока нет"
            text="В онтологии ещё не описаны разделы с карточками или в них нет записей."
          />
        )
      ) : items.length ? (
        <>
          {loading ? (
            <p className="flex items-center gap-2 text-xs text-slate-500" aria-live="polite">
              <Icon name="spinner" className="h-3.5 w-3.5" />
              Обновляем результаты…
            </p>
          ) : null}
          <div className={`grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3 ${loading ? 'opacity-70' : ''}`}>
            {items.map((item) => (
              <RecordCard key={item.ref} item={item} q={q || undefined} onOpen={openItem} />
            ))}
          </div>
        </>
      ) : q ? (
        <EmptyState
          icon="search"
          title="Ничего не найдено"
          text={`По запросу «${q}» подходящих карточек нет. Попробуйте изменить запрос или выбрать другой раздел.`}
          action={
            <button
              type="button"
              className="btn-secondary"
              onClick={() => {
                setSearchInput('');
                navigate({ page: 'records', q: undefined, type: undefined });
              }}
            >
              Сбросить поиск
            </button>
          }
        />
      ) : (
        <EmptyState
          icon="inbox"
          title="В разделе пока нет записей"
          text="Карточки появятся здесь, как только будут добавлены в хранилище."
        />
      )}
    </div>
  );
}

function EmptyState({
  icon,
  title,
  text,
  action,
}: {
  icon: string;
  title: string;
  text: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="card flex flex-col items-center px-5 py-14 text-center">
      <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-slate-100 text-slate-500">
        <Icon name={icon} className="h-6 w-6" />
      </div>
      <h2 className="mt-4 text-lg font-semibold text-slate-900">{title}</h2>
      <p className="mt-1.5 max-w-md text-sm leading-6 text-slate-500">{text}</p>
      {action ? <div className="mt-5">{action}</div> : null}
    </div>
  );
}
