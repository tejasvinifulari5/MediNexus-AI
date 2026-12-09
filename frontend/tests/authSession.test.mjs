import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createAuthSessionController, runForCurrentSession } from '../src/lib/authSession.ts'

function deferred() {
  let resolve
  const promise = new Promise((complete) => {
    resolve = complete
  })
  return { promise, resolve }
}

test('token clearing invalidates a pending request and blocks its follow-up', async () => {
  const auth = createAuthSessionController()
  const route = auth.createRouteScope()
  const session = route.capture()
  const pending = deferred()
  let requestCount = 0

  const firstRequest = runForCurrentSession(session, () => {
    requestCount += 1
    return pending.promise
  })
  auth.invalidate()
  pending.resolve({ ok: true })

  const result = await firstRequest
  assert.equal(result, undefined)
  if (result !== undefined && session.isCurrent()) {
    await runForCurrentSession(session, async () => {
      requestCount += 1
      return { ok: true }
    })
  }
  assert.equal(requestCount, 1)
  route.dispose()
})

test('route unmount invalidates a pending request and blocks its follow-up', async () => {
  const auth = createAuthSessionController()
  const route = auth.createRouteScope()
  const session = route.capture()
  const pending = deferred()
  let requestCount = 0

  const firstRequest = runForCurrentSession(session, () => {
    requestCount += 1
    return pending.promise
  })
  route.dispose()
  pending.resolve({ ok: true })

  const result = await firstRequest
  assert.equal(result, undefined)
  if (result !== undefined && session.isCurrent()) {
    await runForCurrentSession(session, async () => {
      requestCount += 1
      return { ok: true }
    })
  }
  assert.equal(requestCount, 1)
})

test('a newly authenticated route session can make protected requests', async () => {
  const auth = createAuthSessionController()
  auth.invalidate()
  const route = auth.createRouteScope()
  const session = route.capture()
  let requestCount = 0

  const result = await runForCurrentSession(session, async () => {
    requestCount += 1
    return { ok: true }
  })

  assert.deepEqual(result, { ok: true })
  assert.equal(requestCount, 1)
  route.dispose()
})
