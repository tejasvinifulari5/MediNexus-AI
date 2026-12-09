export interface AuthSessionSnapshot {
  generation: number
  isCurrent: () => boolean
}

export interface AuthRouteScope {
  capture: () => AuthSessionSnapshot
  dispose: () => void
}

export interface AuthSessionController {
  invalidate: () => number
  createRouteScope: () => AuthRouteScope
}

export function createAuthSessionController(): AuthSessionController {
  let generation = 0

  return {
    invalidate: () => {
      generation += 1
      return generation
    },
    createRouteScope: () => {
      let active = true
      return {
        capture: () => {
          const capturedGeneration = generation
          return {
            generation: capturedGeneration,
            isCurrent: () => active && capturedGeneration === generation,
          }
        },
        dispose: () => {
          active = false
        },
      }
    },
  }
}

export async function runForCurrentSession<T>(
  session: AuthSessionSnapshot,
  request: () => Promise<T>,
): Promise<T | undefined> {
  if (!session.isCurrent()) return undefined
  const result = await request()
  return session.isCurrent() ? result : undefined
}
