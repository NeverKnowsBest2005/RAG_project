
export function createRequestScope() {
  let generation = 0

  // 获取当前请求所属的生命周期编号
  function capture(): number {
    return generation
  }

  // 判断请求是否仍属于当前生命周期
  function isCurrent(version: number): boolean {
    return version === generation
  }

  // 使之前发出的所有请求失效
  function invalidate(): void {
    generation++
  }

  return {
    capture,
    isCurrent,
    invalidate
  }
}