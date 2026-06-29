import type { Metadata } from "next"
import { Geist_Mono, Nunito } from "next/font/google"

import "./globals.css"
import { AppProviders } from "@/lib/providers"
import { cn } from "@/lib/utils"

const nunito = Nunito({ subsets: ["latin"], variable: "--font-sans" })

const fontMono = Geist_Mono({
  subsets: ["latin"],
  variable: "--font-mono",
})

export const metadata: Metadata = {
  title: "MelaBot · Mela Mela!",
  description: "MelaBot —— 聊天、用量、供应商、技能与记忆，一站式管理你的智能体。",
}

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode
}>) {
  return (
    <html
      lang="zh"
      suppressHydrationWarning
      className={cn("antialiased", fontMono.variable, "font-sans", nunito.variable)}
    >
      <body>
        <AppProviders>{children}</AppProviders>
      </body>
    </html>
  )
}
