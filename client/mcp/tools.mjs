import { Failure } from './api.mjs'

const str = { type: 'string' }
const id = { ...str, minLength: 1 }
const namespace = id
const flag = { type: 'boolean' }
const natural = { type: 'integer', minimum: 0 }
const positive = { ...natural, minimum: 1 }
const limit = { ...positive, maximum: 1000 }
const map = { type: 'object' }
const array = (items, minItems = 0) => ({ type: 'array', items, minItems })
const choice = (...values) => ({ ...str, enum: values })
const object = (properties, required = []) => ({
  type: 'object', properties, required, additionalProperties: false
})
const nullable = { type: ['string', 'null'] }
const expected = { ...natural, description: '0 for creation, current version for replacement' }
const operation = object({
  op: choice('put', 'delete'), id, namespace, expected, kind: id, title: nullable,
  body: nullable, data: {}, metadata: map, external_ids: map, provenance: map,
  event_at: nullable, valid_from: nullable, valid_to: nullable,
  source_id: nullable, target_id: nullable
}, ['id', 'namespace', 'expected'])
const vector = { ...array({ type: 'number' }, 1), maxItems: 16000 }
const filters = { namespace, kind: id, at: natural, after: str, limit }
const timestamp = { ...str, format: 'date-time', description: 'ISO 8601 with Z or UTC offset' }
const column = object({
  name: id, type: choice('text','integer','number','boolean','date','datetime','ref'),
  unit: str, required: flag, choices: array(str, 1), ref_kind: id
}, ['name','type'])
const query = {
  filters: array(object({ column: id, op: choice('eq','ne','gt','gte','lt','lte','contains','is_null'), value: {} }, ['column','op'])),
  sort: array(object({ column: id, desc: flag }, ['column'])), group_by: array(id),
  aggregates: array(object({ op: choice('count','sum','avg','min','max'), column: id, alias: id }, ['op','alias'])),
  limit, offset: natural
}

function invalid() { throw new Failure('invalid_arguments') }
function check(schema, value) {
  const type = Array.isArray(value) ? 'array' : value === null ? 'null' : typeof value
  if (schema.type && ![schema.type].flat().includes(type) &&
      !(schema.type === 'integer' && Number.isSafeInteger(value))) invalid()
  if (schema.enum && !schema.enum.includes(value)) invalid()
  if (type === 'number' && (!Number.isFinite(value) || value < schema.minimum || value > schema.maximum)) invalid()
  if (type === 'string' && value.length < schema.minLength) invalid()
  if (schema.format === 'date-time' && (!/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value) ||
      !Number.isFinite(Date.parse(value)))) invalid()
  if (schema.items) {
    if (value.length < schema.minItems || value.length > schema.maxItems) invalid()
    for (const item of value) check(schema.items, item)
  }
  if (schema.properties) {
    for (const key of schema.required) if (!Object.hasOwn(value, key)) invalid()
    for (const [key, item] of Object.entries(value)) {
      if (!Object.hasOwn(schema.properties, key)) invalid()
      check(schema.properties[key], item)
    }
  }
}

function segment(value) {
  if (value === '.' || value === '..') invalid()
  return encodeURIComponent(value)
}
export function catalog(api) {
  const entries = new Map()
  function add(short, description, inputSchema, run, write = false) {
    const name = 'worldstore_' + short
    if (write && api.profile !== 'writer') return
    const annotations = { readOnlyHint: !write, destructiveHint: write, openWorldHint: false }
    entries.set(name, { spec: { name, description, inputSchema, annotations },
      run(args) { check(inputSchema, args); return run(args) } })
  }
  const get = (path, query) => api.call('GET', path, { query })
  const post = (path, body) => api.call('POST', path, { body })
  const table = value => 'tables/' + segment(value)
  add('me', 'Show effective server permissions.', object({}), async () => {
    const info = await get('me')
    return Object.fromEntries(['id','name','role','owner','read','write','ids'].filter(k => Object.hasOwn(info,k)).map(k => [k,info[k]]))
  })
  add('snapshot', 'Get a global sequence to pin reads.', object({}), () => get('snapshot'))
  add('search', 'Rank live records with q or model and vector. Read matching IDs for details.', object({
    q: str, namespace, kind: id, limit, offset: natural,
    mode: choice('hybrid','fts','trigram','vector'), vector, model: id
  }), args => post('search', { limit: 10, ...args }))
  add('records', 'List live records by ID. Pass last ID as after.', object(filters),
    args => get('records', { limit: 10, ...args }))
  add('read', 'Read record including tombstone. at is a commit sequence.', object({ id, at: natural }, ['id']),
    ({ id, ...args }) => get('records/' + segment(id), args))
  add('history', 'List versions after a commit sequence.', object({ id, after: natural, limit }, ['id']),
    ({ id, ...args }) => get('history/' + segment(id), { limit: 10, ...args }))
  add('sync', 'Read whole commits. Continue with returned seq as after.',
    object({ after: natural, at: natural, namespace, limit }), args => get('sync', { limit: 2, ...args }))
  add('timeline', 'Filter by event time, validity and link endpoints. Pin knowledge with at (seq) or known_at (timestamp), never both. Continue after the last ID.',
    object({ ...filters, known_at: timestamp, event_from: timestamp, event_until: timestamp,
      valid_at: timestamp, source_id: id, target_id: id }), args => {
      if (args.at !== undefined && args.known_at !== undefined) invalid()
      return get('timeline', { limit: 10, ...args })
    })
  add('links', 'Filter one page of records by endpoint. Continue with next_after even on empty matches until null.',
    object({ id, direction: choice('in','out','both'), ...filters }, ['id']),
    async ({ id, direction = 'both', limit = 100, ...args }) => {
      const result = await get('records', { ...args, limit })
      const rows = Array.isArray(result) ? result : result.items
      const items = rows.filter(r => (direction !== 'in' && r.source_id === id) ||
        (direction !== 'out' && r.target_id === id))
      return { items, next_after: rows.length === limit ? rows.at(-1).id : null }
    })
  add('commit', 'Atomic full replacement. Links use source_id and target_id. Delete only on explicit request.',
    object({ ops: { ...array(operation, 1), maxItems: 1000 }, key: id }, ['ops']),
    args => post('commit', args), true)
  add('vector', 'Store embedding for an exact version.', object({ id, version: positive, model: id, vector },
    ['id','version','model','vector']), body => api.call('PUT', 'search/vectors', { body }), true)
  add('table', 'Read table definition.', object({ id }, ['id']), args => get(table(args.id)))
  add('table_put', 'Create a table.', object({ id, namespace, title: str, columns: array(column,1), expected: { type:'integer', enum:[0] } },
    ['id','namespace','title','columns','expected']), args => post('tables', args), true)
  for (const [name, path, fields] of [
    ['row','rows',{ values: map }], ['view','views',{ query: object(query) }]
  ]) {
    add(name + '_put', 'Save table ' + name + '.', object({ table_id: id, id, expected, title: str, ...fields },
      ['table_id','id','expected',...Object.keys(fields)]),
      ({ table_id, ...args }) => post(table(table_id) + '/' + path, args), true)
  }
  add('query', 'Query rows, groups, aggregates or a saved view.', object({ table_id: id, ...query, view_id: id }, ['table_id']),
    ({ table_id, ...args }) => post(table(table_id) + '/query', args))
  add('file_get', 'Download up to 8 MiB as base64.', object({ id, at: natural }, ['id']),
    ({ id, ...query }) => api.call('GET', 'files/' + segment(id), { binary: true, query }))
  add('file_put', 'Upload up to 8 MiB as standard padded base64.', object({ id, namespace, expected, base64: str, title: str, key: id },
    ['id','namespace','expected','base64']), ({ id, base64, ...query }) => {
      const raw = Buffer.from(base64, 'base64')
      if (raw.toString('base64') !== base64) invalid()
      return api.call('PUT', 'files/' + segment(id), { query, raw })
    }, true)
  if (api.tools) {
    for (const name of api.tools) if (!entries.has(name)) throw new Error()
    for (const name of entries.keys()) if (!api.tools.includes(name)) entries.delete(name)
  }
  return entries
}
