"use client"

import { createContext, useCallback, useContext, useEffect, useState } from "react"

import { api, getToken, setToken } from "./api"
import type { UserPublic } from "./types"

interface AuthState {
  user: UserPublic | null
  loading: boolean
  login: (username: string, password: string) => Promise<void>
  register: (username: string, password: string, displayName?: string) => Promise<void>
  logout: () => void
  refresh: () => Promise<void>
}

const AuthContext = createContext<AuthState | null>(null)

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<UserPublic | null>(null)
  const [loading, setLoading] = useState(true)

  const refresh = useCallback(async () => {
    try {
      const me = await api.me()
      setUser(me)
    } catch {
      setUser(null)
    }
  }, [])

  useEffect(() => {
    // 匿名模式后端会回落 default 账户；带 token 则解析真实用户
    void (async () => {
      await refresh()
      setLoading(false)
    })()
  }, [refresh])

  const login = useCallback(async (username: string, password: string) => {
    const res = await api.login(username, password)
    setToken(res.accessToken)
    setUser(res.user)
  }, [])

  const register = useCallback(
    async (username: string, password: string, displayName = "") => {
      const res = await api.register(username, password, displayName)
      setToken(res.accessToken)
      setUser(res.user)
    },
    []
  )

  const logout = useCallback(() => {
    setToken(null)
    setUser(null)
    void refresh()
  }, [refresh])

  return (
    <AuthContext.Provider value={{ user, loading, login, register, logout, refresh }}>
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error("useAuth 必须在 AuthProvider 内使用")
  return ctx
}

export function hasToken(): boolean {
  return !!getToken()
}
