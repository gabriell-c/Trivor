'use client'
import { useState, useId } from 'react'

interface CustomInputProps {
  type?: string
  value: string
  onChange: (value: string) => void
  placeholder?: string
  className?: string
  disabled?: boolean
  showPasswordToggle?: boolean
  ariaLabel?: string
  ariaDescribedBy?: string
  id?: string
}

export function CustomInput({
  type = 'text',
  value,
  onChange,
  placeholder,
  className = '',
  disabled,
  showPasswordToggle,
  ariaLabel,
  ariaDescribedBy,
  id,
}: CustomInputProps) {
  const [showPassword, setShowPassword] = useState(false)
  const actualType = (type === 'password' && showPassword) ? 'text' : type
  const generatedId = useId()
  const inputId = id || generatedId

  return (
    <div className={`relative ${className}`} id={inputId}>
      <input
        id={inputId}
        type={actualType}
        value={value}
        onChange={e => onChange(e.target.value)}
        placeholder={placeholder}
        disabled={disabled}
        aria-label={ariaLabel || placeholder}
        aria-describedby={ariaDescribedBy}
        aria-invalid={false}
        className={`w-full bg-slate-950/80 border rounded-2xl py-3 ${
          type === 'password' ? 'pr-12' : 'pr-4'
        } pl-4 text-sm text-white placeholder-slate-600 focus:outline-none focus:border-purple-500/60 focus:ring-1 focus:ring-purple-500/30 disabled:opacity-50 disabled:cursor-not-allowed transition-all ${
          disabled ? 'border-slate-800' : 'border-slate-700/80'
        }`}
      />
      {showPasswordToggle && (
        <button
          type="button"
          onClick={() => setShowPassword(!showPassword)}
          aria-label={showPassword ? 'Ocultar senha' : 'Mostrar senha'}
          aria-pressed={showPassword}
          className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-300 transition-colors"
        >
          {showPassword ? (
            <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M13.875 18.825A10.05 10.05 0 0112 19c-4.478 0-8.268-2.943-9.543-7a9.97 9.97 0 011.563-3.029m5.858.908a3 3 0 114.243 4.243M9.878 9.878l4.242 4.242M9.88 9.88l-3.29-3.29m7.532 7.532l3.29 3.29M3 3l3.59 3.59m0 0A9.953 9.953 0 0112 5c4.478 0 8.268 2.943 9.543 7a10.025 10.025 0 01-4.132 5.411m0 0L21 21" />
            </svg>
          ) : (
            <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
            </svg>
          )}
        </button>
      )}
    </div>
  )
}
