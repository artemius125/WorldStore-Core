export const FIELD_LABELS: Record<string, string> = {
  additional_information: 'Дополнительные сведения',
  address_at_issue: 'Адрес на момент выдачи',
  author: 'Автор',
  birth_date: 'Дата рождения',
  birth_place: 'Место рождения',
  branch: 'Филиал',
  capacities: 'Квалификационные допуски',
  certificate_count: 'Количество сертификатов',
  certificate_title: 'Название сертификата',
  certificates: 'Сертификаты',
  citizenship: 'Гражданство',
  city: 'Город',
  course: 'Курс',
  distinct_certificate_count: 'Различных сертификатов',
  document_title: 'Название документа',
  education_level: 'Уровень образования',
  father: 'Отец',
  form_series_and_number_on_back: 'Серия и номер на обороте',
  functions: 'Функции',
  grades: 'Оценки',
  graduation_year: 'Год окончания',
  handwritten: 'Рукописный',
  holder_full_name: 'ФИО владельца',
  holder_name_latin: 'ФИО латиницей',
  instructor: 'Преподаватель',
  insurer: 'Страховая компания',
  insurer_phone: 'Телефон страховой',
  issued_by: 'Кем выдан',
  issued_on: 'Дата выдачи',
  issuing_state: 'Государство выдачи',
  language: 'Язык',
  military_commissariat: 'Военный комиссариат',
  mother: 'Мать',
  nationality: 'Национальность',
  number: 'Номер',
  number_display: 'Номер (как в документе)',
  occupation_at_issue: 'Профессия на момент выдачи',
  organization: 'Организация',
  organization_at_issue: 'Организация на момент выдачи',
  place_of_vaccination: 'Место вакцинации',
  policy_type: 'Тип полиса',
  port_of_issue: 'Порт выдачи',
  primary_value: 'Основная ценность',
  program: 'Программа',
  record_date: 'Дата записи',
  record_number: 'Номер записи',
  registered_on: 'Дата регистрации',
  registration_commission: 'Призывная комиссия',
  scan_count: 'Число сканов',
  sections_with_entries: 'Разделы с отметками',
  series: 'Серия',
  service_records: 'Записи о службе',
  sex: 'Пол',
  signed_by: 'Подпись',
  stcw_regulation: 'Правило ПДНВ',
  subject: 'Тема',
  text_role: 'Назначение текста',
  tfoms_phone: 'Телефон ТФОМС',
  vaccinated_on: 'Дата вакцинации',
  vaccine: 'Вакцина',
  vaccine_lot: 'Серия вакцины',
  valid_from: 'Действует с',
  valid_until: 'Действует до',
  validity_note: 'Примечание о сроке',
  voyage_entries: 'Рейсы',
  // nested values
  full_name: 'ФИО',
  name_ru: 'Название',
  name_en: 'Название (англ.)',
  level_ru: 'Уровень',
  level_en: 'Уровень (англ.)',
  limitations: 'Ограничения',
  subject_name: 'Предмет',
  mark: 'Оценка',
  mark_label: 'Результат',
  title_ru: 'Название',
  title_en: 'Название (англ.)',
  vessel: 'Судно',
  imo: 'IMO',
  flag_port: 'Порт приписки',
  ship_type: 'Тип судна',
  shipowner: 'Судовладелец',
  started_on: 'Начало',
  ended_on: 'Окончание',
  position_ru: 'Должность',
  position_en: 'Должность (англ.)',
  gross_tonnage: 'Валовая вместимость',
  service_duration: 'Продолжительность',
  notes: 'Примечания',
  source_pages: 'Страницы источника',
};

const PREFERRED_ORDER = [
  'number', 'series', 'issued_on', 'issued_by', 'birth_date', 'birth_place',
  'valid_from', 'valid_until', 'holder_full_name', 'holder_name_latin',
  'doc_type', 'doc_type_label', 'status', 'bank', 'year',
];

export function fieldLabel(key: string): string {
  if (FIELD_LABELS[key]) return FIELD_LABELS[key];
  const spaced = key.replace(/_/g, ' ').trim();
  return spaced ? spaced.charAt(0).toUpperCase() + spaced.slice(1) : key;
}

export function sortFieldKeys(keys: string[]): string[] {
  const rank = new Map(PREFERRED_ORDER.map((key, index) => [key, index]));
  return [...keys].sort((a, b) => {
    const ra = rank.has(a) ? rank.get(a)! : 1000;
    const rb = rank.has(b) ? rank.get(b)! : 1000;
    if (ra !== rb) return ra - rb;
    return fieldLabel(a).localeCompare(fieldLabel(b), 'ru');
  });
}

export const EVENT_LABELS: Record<string, string> = {
  start: 'Запуск API',
  failure: 'Ошибка сервера',
  health: 'Сбой проверки состояния',
  denied: 'Отказ в доступе',
  slow: 'Медленный ответ',
  login: 'Вход в панель',
  logout: 'Выход из панели',
  inventory: 'Подсчёт вложений',
  issued: 'Выдан ключ',
  revoked: 'Отозван ключ',
  conflict: 'Конфликт версий',
  missing: 'Файл не найден',
  corrupt: 'Ошибка целостности файла',
  api_down: 'API остановлен',
  api_unhealthy: 'Сбой проверки API',
  health_failed: 'Нет ответа HTTPS',
  db_down: 'База данных недоступна',
  disk_low: 'Осталось до 20% диска',
  disk_elevated: 'Мало места на диске',
  disk_critical: 'Диск почти заполнен',
  disk_unknown: 'Не удалось измерить диск',
  metrics_stale: 'Замеры устарели',
  cert_expiring: 'Срок сертификата истекает',
  cert_invalid: 'Ошибка сертификата',
  maintenance: 'Обслуживание',
  integrity_failed: 'Нарушена целостность',
  integrity_stale: 'Проверка целостности устарела',
  growth_stale: 'Статистика роста устарела',
  growth_fast: 'Диск может заполниться',
  restart_failed: 'Не удалось перезапустить API',
  restart_limited: 'Лимит перезапусков',
  notify_failed: 'Ошибка уведомления',
  state_invalid: 'Повреждён отчёт наблюдателя',
  restart_attempt: 'Попытка перезапуска',
  restart_done: 'API перезапущен',
  notified: 'Уведомление отправлено',
  recovered: 'Уведомление о восстановлении отправлено',
};

export function eventLabel(kind: string): string {
  if (kind.startsWith('cleared_')) return 'Устранено: ' + eventLabel(kind.slice(8));
  return EVENT_LABELS[kind] || 'Событие сервера';
}

export const COMPONENT_LABELS: Record<string, string> = {
  api: 'API',
  search: 'Поиск',
  files: 'Вложения',
  tables: 'Данные',
  tokens: 'Доступы',
  admin: 'Панель владельца',
  journal: 'Закрытый раздел',
  legacy: 'Старые данные',
  commit: 'Запись',
  db: 'База данных',
  watchdog: 'Наблюдатель',
};

export const BAD_EVENTS = new Set([
  'api_down', 'api_unhealthy', 'db_down', 'health_failed', 'failure', 'conflict',
  'missing', 'corrupt', 'integrity_failed', 'restart_failed', 'notify_failed',
  'disk_critical', 'cert_invalid', 'state_invalid',
]);

export const WARN_EVENTS = new Set([
  'denied', 'slow', 'health', 'metrics_stale', 'disk_low', 'disk_elevated',
  'disk_unknown', 'cert_expiring', 'maintenance', 'integrity_stale',
  'growth_stale', 'growth_fast', 'restart_attempt', 'restart_limited',
  'notified', 'recovered',
]);

export type EventLevel = 'bad' | 'warn' | 'info';

export function eventLevel(kind: string): EventLevel {
  if (kind.startsWith('cleared_')) return 'info';
  if (BAD_EVENTS.has(kind) || kind.endsWith('_down') || kind.endsWith('_failed')) return 'bad';
  if (WARN_EVENTS.has(kind)) return 'warn';
  return 'info';
}

const SCOPE_LABELS: Record<string, string> = {
  '*': 'Все разделы',
  main: 'Основные записи',
  documents: 'Документы',
  ontology: 'Описание разделов',
  legacy: 'Старые данные',
  journal: 'Закрытый раздел',
};

export function scopeLabel(namespace: string): string {
  if (SCOPE_LABELS[namespace]) return SCOPE_LABELS[namespace];
  const readable = namespace.replace(/[_-]+/g, ' ').trim();
  return readable ? readable.charAt(0).toUpperCase() + readable.slice(1) : 'Раздел';
}

export function scopeList(namespaces: string[]): string {
  return namespaces.length ? namespaces.map(scopeLabel).join(', ') : '—';
}
