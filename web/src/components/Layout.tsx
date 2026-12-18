import type { ReactNode } from 'react';
import type { Section, User } from '../types';
import { Icon } from './Icon';

export type PageKey = 'records' | 'state' | 'access';

type LayoutProps = {
  user: User;
  page: PageKey;
  activeType?: string;
  sections: Section[];
  onNavigate: (patch: { page: PageKey; type?: string; record?: string; q?: string }) => void;
  onLogout: () => void;
  children: ReactNode;
};

export function Layout({ user, page, activeType, sections, onNavigate, onLogout, children }: LayoutProps) {
  const navItems: { key: PageKey; label: string; icon: string; show: boolean }[] = [
    { key: 'records', label: 'Записи', icon: 'records', show: true },
    { key: 'state', label: 'Состояние', icon: 'activity', show: user.owner },
    { key: 'access', label: 'Доступы', icon: 'key', show: user.owner },
  ];
  const visibleNav = navItems.filter((item) => item.show);
  const roleLabel = user.owner ? 'Владелец' : user.role === 'writer' ? 'Запись' : 'Чтение';

  function goPage(key: PageKey) {
    if (key === 'records') onNavigate({ page: 'records', type: undefined, q: undefined, record: undefined });
    else onNavigate({ page: key });
  }

  function goSection(type?: string) {
    onNavigate({ page: 'records', type, q: undefined, record: undefined });
  }

  return (
    <div className="min-h-screen bg-slate-50 lg:flex">
      <aside className="sticky top-0 hidden h-screen w-64 shrink-0 flex-col border-r border-slate-200 bg-white lg:flex">
        <div className="flex items-center gap-3 px-5 py-5">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-brand-600 text-white shadow-sm">
            <Icon name="logo" className="h-6 w-6" />
          </div>
          <div className="min-w-0">
            <p className="text-base font-bold tracking-tight text-slate-900">WorldStore</p>
            <p className="text-xs text-slate-500">Личное хранилище</p>
          </div>
        </div>
        <nav className="flex-1 overflow-y-auto px-3 py-2" aria-label="Разделы">
          <div className="space-y-1">
            {visibleNav.map((item) => {
              const active = page === item.key;
              const isRecords = item.key === 'records';
              return (
                <div key={item.key}>
                  <button
                    type="button"
                    className={`nav-item ${active ? 'nav-item-active' : 'nav-item-idle'}`}
                    onClick={() => goPage(item.key)}
                    aria-current={active ? 'page' : undefined}
                  >
                    <Icon name={item.icon} className="h-5 w-5 shrink-0" />
                    {item.label}
                  </button>
                  {isRecords ? (
                    <div className="mt-1 space-y-0.5 border-l border-slate-200 pl-3 ml-4">
                      <button
                        type="button"
                        className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-sm transition-colors ${
                          page === 'records' && !activeType
                            ? 'bg-slate-100 font-semibold text-slate-900'
                            : 'text-slate-500 hover:bg-slate-50 hover:text-slate-800'
                        }`}
                        onClick={() => goSection(undefined)}
                      >
                        <span>Все записи</span>
                      </button>
                      {sections.map((section) => {
                        const subActive = page === 'records' && activeType === section.key;
                        return (
                          <button
                            key={section.key}
                            type="button"
                            className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-sm transition-colors ${
                              subActive
                                ? 'bg-brand-50 font-semibold text-brand-800'
                                : 'text-slate-500 hover:bg-slate-50 hover:text-slate-800'
                            }`}
                            onClick={() => goSection(section.key)}
                          >
                            <span className="truncate">{section.title}</span>
                            <span className="shrink-0 text-xs tabular-nums text-slate-500">{section.count}</span>
                          </button>
                        );
                      })}
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        </nav>
        <div className="border-t border-slate-100 p-4">
          <div className="mb-3 flex items-center gap-3">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-slate-100 text-slate-500">
              <Icon name="user" className="h-4 w-4" />
            </div>
            <div className="min-w-0">
              <p className="truncate text-sm font-medium text-slate-800">{user.owner ? 'Владелец' : user.name}</p>
              <p className="text-xs text-slate-500">{roleLabel}</p>
            </div>
          </div>
          <button type="button" className="btn-secondary w-full" onClick={onLogout}>
            <Icon name="logout" className="h-4 w-4" />
            Выйти
          </button>
        </div>
      </aside>

      <div className="min-w-0 flex-1">
        <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur lg:hidden">
          <div className="flex items-center justify-between gap-3 px-4 pt-3">
            <div className="flex items-center gap-2.5">
              <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-brand-600 text-white">
                <Icon name="logo" className="h-5 w-5" />
              </div>
              <span className="text-base font-bold tracking-tight text-slate-900">WorldStore</span>
            </div>
            <button type="button" className="btn-ghost rounded-lg p-2" onClick={onLogout} aria-label="Выйти">
              <Icon name="logout" className="h-4 w-4" />
            </button>
          </div>
          <nav className="flex gap-1 overflow-x-auto px-3 py-2 no-scrollbar" aria-label="Разделы">
            {visibleNav.map((item) => {
              const active = page === item.key;
              return (
                <button
                  key={item.key}
                  type="button"
                  className={`inline-flex min-w-0 flex-1 items-center justify-center gap-1.5 rounded-lg px-2 py-2 text-xs font-semibold transition-colors sm:text-sm ${
                    active ? 'bg-brand-50 text-brand-800' : 'text-slate-600 hover:bg-slate-100'
                  }`}
                  onClick={() => goPage(item.key)}
                  aria-current={active ? 'page' : undefined}
                >
                  <Icon name={item.icon} className="h-4 w-4 shrink-0" />
                  <span className="truncate">{item.label}</span>
                </button>
              );
            })}
          </nav>
          {page === 'records' && sections.length ? (
            <div className="flex gap-1.5 overflow-x-auto border-t border-slate-100 px-3 py-2 no-scrollbar">
              <button
                type="button"
                className={`shrink-0 rounded-full px-3 py-1.5 text-xs font-medium transition-colors ${
                  !activeType ? 'bg-slate-900 text-white' : 'bg-slate-100 text-slate-600'
                }`}
                onClick={() => goSection(undefined)}
              >
                Все
              </button>
              {sections.map((section) => (
                <button
                  key={section.key}
                  type="button"
                  className={`shrink-0 rounded-full px-3 py-1.5 text-xs font-medium transition-colors ${
                    activeType === section.key ? 'bg-slate-900 text-white' : 'bg-slate-100 text-slate-600'
                  }`}
                  onClick={() => goSection(section.key)}
                >
                  {section.title} · {section.count}
                </button>
              ))}
            </div>
          ) : null}
        </header>
        <main className="mx-auto w-full max-w-6xl px-4 py-6 sm:px-6 lg:px-10 lg:py-8">{children}</main>
      </div>
    </div>
  );
}
