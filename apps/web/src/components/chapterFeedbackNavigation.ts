import { createContext } from 'react'

export const ChapterFeedbackNavigation = createContext<{
  disabled: boolean
  enter: () => void
} | null>(null)
