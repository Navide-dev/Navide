import { describe, expect, it } from 'vitest'
import { SECRET_MASK, clearSecretFields, isSecretField, maskAxSecrets, maskSnapshotSecrets, redactSecrets, secretNodeIds, signInFields, snapshotFields } from './webSecretGuard'

describe('snapshotFields', () => {
  it('reads inputs and textareas with their attributes, values and frame', () => {
    const strings = ['INPUT', 'type', 'password', 'TEXTAREA', 'DIV', 'f1', 'autocomplete', 'username current-password', 'v1', 'v2']
    const fields = snapshotFields({
      strings,
      documents: [{
        frameId: 5,
        nodes: {
          nodeName: [0, 4, 3, 0],
          backendNodeId: [10, 11, 12, 13],
          attributes: [[1, 2], [], [], [6, 7]],
          inputValue: { index: [0, 3], value: [8, 9] },
        },
      }],
    })
    expect(fields).toEqual([
      { frameId: 'f1', documentUrl: '', backendNodeId: 10, nodeName: 'INPUT', attributes: { type: 'password' }, secret: true, value: 'v1' },
      { frameId: 'f1', documentUrl: '', backendNodeId: 12, nodeName: 'TEXTAREA', attributes: {}, secret: false, value: '' },
      { frameId: 'f1', documentUrl: '', backendNodeId: 13, nodeName: 'INPUT', attributes: { autocomplete: 'username current-password' }, secret: true, value: 'v2' },
    ])
  })

  it('reads nothing from a malformed snapshot', () => {
    expect(snapshotFields(null)).toEqual([])
    expect(snapshotFields({ documents: 'x', strings: [] })).toEqual([])
  })
})

describe('isSecretField', () => {
  it('matches password inputs and password autocomplete, case-insensitively', () => {
    expect(isSecretField('input', { type: ' PassWord ' })).toBe(true)
    expect(isSecretField('INPUT', { type: 'text', autocomplete: 'section-a New-Password' })).toBe(true)
    expect(isSecretField('INPUT', { type: 'text', autocomplete: 'username' })).toBe(false)
    expect(isSecretField('TEXTAREA', { type: 'password' })).toBe(false)
  })
})

describe('signInFields', () => {
  const field = (id: number, attributes: Record<string, string>, documentUrl = 'https://example.com/login', frameId = 'main') => ({
    frameId, documentUrl, backendNodeId: id, nodeName: 'INPUT', attributes, secret: attributes.type === 'password', value: '',
  })

  it('picks the sign-in password field and the user name field before it', () => {
    const fields = [
      field(1, { type: 'search' }),
      field(2, { type: 'email' }),
      field(3, { type: 'password', autocomplete: 'new-password' }),
      field(4, { type: 'text', autocomplete: 'username' }),
      field(5, { type: 'password', autocomplete: 'current-password' }),
    ]
    const picked = signInFields(fields, 'https://example.com')
    expect(picked?.password.backendNodeId).toBe(5)
    expect(picked?.username?.backendNodeId).toBe(4)
  })

  it('never uses a field of another origin, and has nothing without a password field', () => {
    const elsewhere = [field(1, { type: 'text' }, 'https://evil.example/'), field(2, { type: 'password' }, 'https://evil.example/')]
    expect(signInFields(elsewhere, 'https://example.com')).toBeNull()
    expect(signInFields([field(1, { type: 'text' })], 'https://example.com')).toBeNull()
    const mixed = [field(1, { type: 'text' }, 'https://evil.example/', 'frame-2'), field(2, { type: 'password' })]
    expect(signInFields(mixed, 'https://example.com')).toEqual({ username: null, password: mixed[1] })
  })

  it('skips disabled and read-only fields', () => {
    const fields = [field(1, { type: 'text' }), field(2, { type: 'password', disabled: '' }), field(3, { type: 'password' })]
    expect(signInFields(fields, 'https://example.com')?.password.backendNodeId).toBe(3)
  })
})

describe('redactSecrets', () => {
  // Fake values built at run time: nothing here is a real secret.
  const long = ['pw', Math.random().toString(36).slice(2, 10)].join('-')

  it('masks a secret wherever it appears, keys included, and a short one only as a whole string', () => {
    const value = { a: `before ${long} after`, list: [long, 'ab', 'xaby'], [long]: 1, n: 3, nil: null }
    expect(redactSecrets(value, [long, 'ab'])).toEqual({
      a: `before ${SECRET_MASK} after`, list: [SECRET_MASK, SECRET_MASK, 'xaby'], [SECRET_MASK]: 1, n: 3, nil: null,
    })
  })

  it('returns the value untouched with no secrets, and escapes regex characters', () => {
    const value = { a: 'x' }
    expect(redactSecrets(value, [])).toBe(value)
    expect(redactSecrets('a.b*c+d and axbbc', ['.b*c+'])).toBe(`a${SECRET_MASK}d and axbbc`)
  })
})

describe('clearSecretFields', () => {
  it('empties only password fields holding a value, one isolated world per frame', async () => {
    const calls: Array<{ method: string; params?: Record<string, unknown> }> = []
    const send = async (method: string, params?: Record<string, unknown>) => {
      calls.push({ method, ...(params === undefined ? {} : { params }) })
      if (method === 'Page.createIsolatedWorld') return { executionContextId: 4 }
      if (method === 'DOM.resolveNode') return { object: { objectId: `o-${String(params?.backendNodeId)}` } }
      return {}
    }
    const base = { frameId: 'f', documentUrl: '', nodeName: 'INPUT', attributes: {} }
    const cleared = await clearSecretFields(send, [
      { ...base, backendNodeId: 1, secret: true, value: 'typed' },
      { ...base, backendNodeId: 2, secret: true, value: '' },
      { ...base, backendNodeId: 3, secret: false, value: 'alice' },
      { ...base, backendNodeId: 4, secret: true, value: 'again' },
    ])
    expect(cleared).toBe(2)
    expect(calls.filter(call => call.method === 'Page.createIsolatedWorld')).toHaveLength(1)
    expect(calls.filter(call => call.method === 'Runtime.callFunctionOn').map(call => call.params?.objectId)).toEqual(['o-1', 'o-4'])
    expect(calls.filter(call => call.method === 'Runtime.releaseObject')).toHaveLength(2)
  })
})

describe('maskSnapshotSecrets', () => {
  it('masks password, secret-autocomplete and filled nodes without touching a shared string', () => {
    // strings: 0 INPUT, 1 type, 2 password, 3 shared, 4 autocomplete, 5 new-password, 6 TEXTAREA, 7 value
    const snapshot = {
      strings: ['INPUT', 'type', 'password', 'shared', 'autocomplete', 'new-password', 'TEXTAREA', 'value'],
      documents: [{
        nodes: {
          nodeName: [0, 0, 0, 6],
          backendNodeId: [1, 2, 3, 4],
          attributes: [[1, 2, 7, 3], [4, 5], [], []],
          inputValue: { index: [0, 1, 2], value: [3, 3, 3] },
          textValue: { index: [3], value: [3] },
        },
      }],
    }
    const masked = maskSnapshotSecrets(snapshot, new Set([4])) as typeof snapshot
    const at = (index: number) => masked.strings[index]
    expect(masked.documents[0].nodes.inputValue.value.map(at)).toEqual([SECRET_MASK, SECRET_MASK, 'shared'])
    expect(masked.documents[0].nodes.textValue.value.map(at)).toEqual([SECRET_MASK])
    expect(at(masked.documents[0].nodes.attributes[0][3])).toBe(SECRET_MASK)
    expect(masked.strings.slice(0, 8)).toEqual(snapshot.strings)
    expect(snapshot.documents[0].nodes.inputValue.value).toEqual([3, 3, 3])
  })

  it('leaves a snapshot with no secret field as it is', () => {
    const snapshot = { strings: ['INPUT', 'v'], documents: [{ nodes: { nodeName: [0], backendNodeId: [1], attributes: [[]], inputValue: { index: [0], value: [1] } } }] }
    expect(maskSnapshotSecrets(snapshot, new Set())).toEqual(snapshot)
  })
})

describe('maskAxSecrets', () => {
  it('masks the value of the nodes given, from the fields that are secret or filled', () => {
    const base = { frameId: 'f', documentUrl: '', nodeName: 'INPUT', attributes: {}, value: '' }
    const ids = secretNodeIds([{ ...base, backendNodeId: 1, secret: true }, { ...base, backendNodeId: 2, secret: false }, { ...base, backendNodeId: 3, secret: false }], new Set([3]))
    expect([...ids]).toEqual([1, 3])
    const tree = { nodes: [
      { backendDOMNodeId: 1, value: { type: 'string', value: 'a' } },
      { backendDOMNodeId: 2, value: { type: 'string', value: 'b' } },
      { backendDOMNodeId: 3, value: { type: 'string', value: 'c' } },
      { nodeId: 'root' },
    ] }
    const masked = maskAxSecrets(tree, ids) as typeof tree
    expect(masked.nodes.map(node => node.value?.value)).toEqual([SECRET_MASK, 'b', SECRET_MASK, undefined])
  })
})

describe('masking what a secret field draws', () => {
  it('masks the shadow text under a secret field in a snapshot, not text elsewhere', () => {
    // strings: 0 INPUT, 1 type, 2 password, 3 #shadow-root, 4 DIV, 5 #text, 6 drawn, 7 P, 8 visible
    const snapshot = {
      strings: ['INPUT', 'type', 'password', '#shadow-root', 'DIV', '#text', 'drawn', 'P', 'visible'],
      documents: [{
        nodes: {
          nodeName: [7, 5, 0, 3, 4, 5],
          parentIndex: [-1, 0, -1, 2, 3, 4],
          nodeValue: [-1, 8, -1, -1, -1, 6],
          backendNodeId: [1, 2, 3, 4, 5, 6],
          attributes: [[], [], [1, 2], [], [], []],
        },
      }],
    }
    const masked = maskSnapshotSecrets(snapshot, new Set()) as typeof snapshot
    expect(masked.documents[0].nodes.nodeValue.map(index => (index < 0 ? null : masked.strings[index])))
      .toEqual([null, 'visible', null, null, null, SECRET_MASK])
  })

  it('masks the name and value of every accessibility node under a secret field', () => {
    const tree = { nodes: [
      { nodeId: '1', backendDOMNodeId: 10, childIds: ['2'], value: { type: 'string', value: 'v' }, name: { type: 'computedString', value: 'Password' } },
      { nodeId: '2', childIds: ['3'], name: { type: 'computedString', value: 'drawn' } },
      { nodeId: '3', name: { type: 'computedString', value: 'drawn' }, value: { type: 'string', value: 'drawn' } },
      { nodeId: '4', name: { type: 'computedString', value: 'Sign in' } },
    ] }
    const masked = maskAxSecrets(tree, new Set([10])) as { nodes: Array<{ name?: { value: string }; value?: { value: string } }> }
    expect(masked.nodes.map(node => [node.name?.value, node.value?.value])).toEqual([
      ['Password', SECRET_MASK], [SECRET_MASK, undefined], [SECRET_MASK, SECRET_MASK], ['Sign in', undefined],
    ])
  })
})

describe('masking what a secret field draws, in layout and at depth', () => {
  it('masks the layout text of nodes under a secret field', () => {
    // strings: 0 INPUT, 1 type, 2 password, 3 #text, 4 drawn, 5 P, 6 visible
    const snapshot = {
      strings: ['INPUT', 'type', 'password', '#text', 'drawn', 'P', 'visible'],
      documents: [{
        nodes: { nodeName: [0, 3, 5, 3], parentIndex: [-1, 0, -1, 2], nodeValue: [-1, 4, -1, 6], backendNodeId: [1, 2, 3, 4], attributes: [[1, 2], [], [], []] },
        layout: { nodeIndex: [0, 1, 3], text: [-1, 4, 6], bounds: [[], [], []] },
        textBoxes: { layoutIndex: [1, 2], start: [0, 0], length: [5, 7], bounds: [[], []] },
      }],
    }
    const masked = maskSnapshotSecrets(snapshot, new Set()) as typeof snapshot
    expect(masked.documents[0].layout.text.map(index => (index < 0 ? null : masked.strings[index]))).toEqual([null, SECRET_MASK, 'visible'])
  })

  it('handles nesting far deeper than the call stack', () => {
    const depth = 200_000
    const parentIndex = Array.from({ length: depth }, (_, i) => i - 1)
    const nodeName = Array.from({ length: depth }, (_, i) => (i === 0 ? 0 : i === depth - 1 ? 2 : 1))
    const nodeValue = Array.from({ length: depth }, (_, i) => (i === depth - 1 ? 4 : -1))
    const snapshot = {
      strings: ['INPUT', 'DIV', '#text', 'type', 'drawn', 'password'],
      documents: [{ nodes: { nodeName, parentIndex, nodeValue, backendNodeId: parentIndex.map((_, i) => i + 1), attributes: nodeName.map((_, i) => (i === 0 ? [3, 5] : [])) } }],
    }
    const masked = maskSnapshotSecrets(snapshot, new Set()) as typeof snapshot
    expect(masked.strings[masked.documents[0].nodes.nodeValue[depth - 1]]).toBe(SECRET_MASK)

    const nodes = Array.from({ length: depth }, (_, i) => ({
      nodeId: String(i), ...(i === 0 ? { backendDOMNodeId: 1 } : {}),
      ...(i < depth - 1 ? { childIds: [String(i + 1)] } : {}), name: { type: 'computedString', value: 'drawn' },
    }))
    const tree = maskAxSecrets({ nodes }, new Set([1])) as { nodes: Array<{ name: { value: string } }> }
    expect(tree.nodes[depth - 1].name.value).toBe(SECRET_MASK)
  })
})
