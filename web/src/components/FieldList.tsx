import type { ReactNode } from 'react';
import { formatIsoDate } from '../lib/format';
import { fieldLabel, sortFieldKeys } from '../lib/labels';

const HIDDEN_KEYS = new Set([
  'source_pages', 'sha256', 'file_id', 'source_relative_path', 'ontology_version',
  'source_folder', 'attachments', 'role',
]);

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return value != null && typeof value === 'object' && !Array.isArray(value);
}

function isComplex(value: unknown): boolean {
  return Array.isArray(value) || isPlainObject(value);
}

export function HumanValue({ value }: { value: unknown }) {
  if (value == null || value === '') return <span className="text-slate-500">—</span>;
  if (typeof value === 'boolean') return <>{value ? 'Да' : 'Нет'}</>;
  if (typeof value === 'string') {
    const date = formatIsoDate(value);
    if (date) return <>{date}</>;
    if (/^\d{4}-\d{2}-\d{2}T/.test(value)) {
      const parsed = new Date(value);
      if (!Number.isNaN(parsed.getTime())) {
        return <>{parsed.toLocaleString('ru-RU', {
          day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit',
        })}</>;
      }
    }
    return <>{value}</>;
  }
  if (typeof value === 'number') return <>{String(value)}</>;
  return <>{String(value)}</>;
}

function ObjectRows({ value }: { value: Record<string, unknown> }) {
  const keys = Object.keys(value).filter((key) => !HIDDEN_KEYS.has(key));
  return (
    <div className="space-y-1.5 rounded-xl border border-slate-200 bg-slate-50/60 p-3">
      {keys.map((key) => (
        <div key={key} className="flex flex-col gap-0.5 text-sm sm:flex-row sm:gap-3">
          <span className="shrink-0 text-slate-500 sm:w-48">{fieldLabel(key)}</span>
          <span className="min-w-0 break-words text-slate-800">
            {isComplex(value[key])
              ? <ComplexValue fieldKey={key} value={value[key]} />
              : <HumanValue value={value[key]} />}
          </span>
        </div>
      ))}
    </div>
  );
}

function GradesList({ items }: { items: unknown[] }) {
  return (
    <div className="overflow-hidden rounded-xl border border-slate-200">
      {items.map((item, index) => {
        if (!isPlainObject(item)) return null;
        return (
          <div
            key={index}
            className="flex items-center justify-between gap-4 border-b border-slate-100 px-3.5 py-2 text-sm last:border-b-0 odd:bg-slate-50/50"
          >
            <span className="text-slate-700">{String(item.subject ?? '—')}</span>
            <span className="shrink-0 font-medium text-slate-800">
              {item.mark_label ? String(item.mark_label) : String(item.mark ?? '—')}
              {item.mark != null ? <span className="ml-1.5 text-xs text-slate-500">{String(item.mark)}</span> : null}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function CertificateCards({ items }: { items: unknown[] }) {
  return (
    <div className="space-y-2.5">
      {items.map((item, index) => {
        if (!isPlainObject(item)) return null;
        const title = item.title_ru || item.title || item.title_en || 'Сертификат';
        return (
          <div key={index} className="rounded-xl border border-slate-200 bg-slate-50/50 p-3.5">
            <p className="text-sm font-medium text-slate-800">{String(title)}</p>
            {item.title_en && item.title_ru ? (
              <p className="mt-0.5 text-xs text-slate-500">{String(item.title_en)}</p>
            ) : null}
            <div className="mt-2 grid grid-cols-1 gap-x-6 gap-y-1 text-xs text-slate-600 sm:grid-cols-2">
              {Object.keys(item)
                .filter((key) => !['title_ru', 'title_en', 'title'].includes(key) && !HIDDEN_KEYS.has(key))
                .map((key) => (
                  <div key={key} className="flex gap-2">
                    <span className="text-slate-500">{fieldLabel(key)}:</span>
                    <span className="min-w-0 break-words text-slate-700">
                      {isComplex(item[key])
                        ? <ComplexValue fieldKey={key} value={item[key]} />
                        : <HumanValue value={item[key]} />}
                    </span>
                  </div>
                ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}

function SimpleCardList({ items }: { items: unknown[] }) {
  return (
    <div className="space-y-2.5">
      {items.map((item, index) => {
        if (!isPlainObject(item)) return null;
        const title = item.name_ru || item.vessel || item.name_en || item.name || item.title_ru;
        const keys = Object.keys(item).filter(
          (key) => key !== 'name_ru' && key !== 'vessel' && !HIDDEN_KEYS.has(key),
        );
        return (
          <div key={index} className="rounded-xl border border-slate-200 bg-slate-50/50 p-3.5">
            {title ? <p className="text-sm font-medium text-slate-800">{String(title)}</p> : null}
            {item.name_en && item.name_ru ? (
              <p className="mt-0.5 text-xs text-slate-500">{String(item.name_en)}</p>
            ) : null}
            {keys.length ? (
              <div className="mt-2 grid grid-cols-1 gap-x-6 gap-y-1 text-xs text-slate-600 sm:grid-cols-2">
                {keys.map((key) => (
                  <div key={key} className="flex gap-2">
                    <span className="shrink-0 text-slate-500">{fieldLabel(key)}:</span>
                    <span className="min-w-0 break-words text-slate-700">
                      {isComplex(item[key])
                        ? <ComplexValue fieldKey={key} value={item[key]} />
                        : <HumanValue value={item[key]} />}
                    </span>
                  </div>
                ))}
              </div>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

function ComplexValue({ fieldKey, value }: { fieldKey: string; value: unknown }): ReactNode {
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
    return <HumanValue value={value} />;
  }
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="text-slate-500">—</span>;
    if (fieldKey === 'grades' && value.every(isPlainObject)) return <GradesList items={value} />;
    if (fieldKey === 'certificates' && value.every(isPlainObject)) return <CertificateCards items={value} />;
    if (value.every((item) => typeof item === 'string' || typeof item === 'number')) {
      return (
        <ul className="list-disc space-y-1 pl-5 text-sm text-slate-700 marker:text-slate-300">
          {value.map((item, index) => <li key={index}><HumanValue value={item} /></li>)}
        </ul>
      );
    }
    if (value.every(isPlainObject)) return <SimpleCardList items={value} />;
    return (
      <ul className="list-disc space-y-1 pl-5 text-sm text-slate-700 marker:text-slate-300">
        {value.map((item, index) => <li key={index}><HumanValue value={item} /></li>)}
      </ul>
    );
  }
  if (isPlainObject(value)) return <ObjectRows value={value} />;
  return <HumanValue value={value} />;
}

export function FieldsBlock({ fields }: { fields: Record<string, unknown> }) {
  const keys = sortFieldKeys(Object.keys(fields).filter((key) => !HIDDEN_KEYS.has(key)));
  if (!keys.length) {
    return <p className="text-sm text-slate-500">Дополнительных сведений в карточке нет.</p>;
  }
  const scalarKeys = keys.filter((key) => !isComplex(fields[key]));
  const complexKeys = keys.filter((key) => isComplex(fields[key]));
  return (
    <div className="space-y-5">
      {scalarKeys.length ? (
        <dl className="grid grid-cols-1 gap-x-8 gap-y-4 sm:grid-cols-2">
          {scalarKeys.map((key) => (
            <div key={key} className="min-w-0 border-b border-slate-100 pb-3 last:border-b-0">
              <dt className="text-xs font-medium text-slate-500">{fieldLabel(key)}</dt>
              <dd className="mt-1 break-words text-sm font-medium text-slate-800">
                <HumanValue value={fields[key]} />
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
      {complexKeys.map((key) => (
        <div key={key}>
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">{fieldLabel(key)}</h3>
          <ComplexValue fieldKey={key} value={fields[key]} />
        </div>
      ))}
    </div>
  );
}
