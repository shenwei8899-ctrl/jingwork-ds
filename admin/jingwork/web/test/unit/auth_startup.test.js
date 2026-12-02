import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import test from 'node:test'
import { parse } from 'vue/compiler-sfc'
import { ref } from 'vue'

const source = readFileSync(new URL('../../src/App.vue', import.meta.url), 'utf8')
const { descriptor } = parse(source)
const script = descriptor.scriptSetup.content.replace(/^import .*\n/gm, '')

test('已有登录标记的认证启动不发起 Agent 预取，仍维护会话探活生命周期', async () => {
  let mounted
  let unmounted
  let initializations = 0
  const listeners = new Map()
  const timers = new Set()
  const window = {
    addEventListener: (name, callback) => listeners.set(name, callback),
    removeEventListener: name => listeners.delete(name),
    setInterval: () => { timers.add(123); return 123 },
    clearInterval: id => timers.delete(id)
  }
  const user = { token: 'legacy-test-token', isLoggedIn: true }
  runInNewContext(script, {
    ref,
    useAgentStore: () => ({ initialize: async () => { initializations++ } }),
    useUserStore: () => user,
    useThemeStore: () => ({}),
    useRouter: () => ({}),
    onMounted: callback => { mounted = callback },
    onUnmounted: callback => { unmounted = callback },
    window,
    document: {
      addEventListener: (name, callback) => listeners.set(name, callback),
      removeEventListener: name => listeners.delete(name)
    },
    iamApi: { session: async () => { throw new Error('Unexpected initial session request') } }
  })
  await mounted()
  assert.equal(initializations, 0, '认证入口不能凭持久标记预取工作区身份数据')
  assert.equal(listeners.size, 2)
  assert.equal(timers.size, 1)
  unmounted()
  assert.equal(listeners.size, 0)
  assert.equal(timers.size, 0)
})
