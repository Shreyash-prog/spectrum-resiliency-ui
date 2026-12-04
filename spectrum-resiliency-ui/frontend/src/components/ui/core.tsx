// Small UI primitives: Button, inputs, Badge, Card, Spinner, Skeleton, Switch,
// Segmented, Tabs, EmptyState, Kbd, Tooltip.
import { cloneElement, forwardRef, isValidElement, useId, type ButtonHTMLAttributes, type ReactElement, type InputHTMLAttributes, type ReactNode, type TextareaHTMLAttributes } from 'react'
import { motion } from 'framer-motion'
import { EASE } from './motion'
import { Loader2 } from 'lucide-react'
import { cn } from '@/lib/utils'

type Variant = 'primary' | 'secondary' | 'ghost' | 'danger' | 'subtle'
type Size = 'sm' | 'md' | 'lg' | 'icon'

const VARIANTS: Record<Variant, string> = {
  primary: 'bg-gradient-to-r from-[#0060c8] via-[#0068d6] to-[#0a74a6] text-white shadow-[0_1px_0_rgb(255_255_255/0.2)_inset,0_6px_16px_-8px_rgb(0_115_209/0.7)] hover:shadow-[0_1px_0_rgb(255_255_255/0.2)_inset,0_10px_22px_-8px_rgb(0_115_209/0.85)] hover:brightness-105 disabled:opacity-50 disabled:shadow-none',
  secondary: 'bg-surface text-ink border border-line hover:border-line-strong hover:bg-sunken',
  ghost: 'text-ink-2 hover:bg-sunken hover:text-ink',
  danger: 'bg-bad text-white hover:brightness-110 disabled:opacity-50',
  subtle: 'bg-brand-50 text-brand-700 hover:bg-brand-100',
}
const SIZES: Record<Size, string> = {
  sm: 'h-8 px-3 text-[13px] gap-1.5 rounded-lg',
  md: 'h-10 px-4 text-[14px] gap-2 rounded-lg',
  lg: 'h-11 px-5 text-[15px] gap-2 rounded-xl',
  icon: 'h-9 w-9 rounded-lg justify-center',
}

export type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: Size; loading?: boolean; icon?: ReactNode }

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = 'secondary', size = 'md', loading, icon, className, children, disabled, ...rest }, ref,
) {
  return (
    <button
      ref={ref}
      disabled={disabled || loading}
      className={cn('inline-flex items-center font-semibold whitespace-nowrap transition-[background-color,border-color,color,box-shadow,transform] duration-150 active:translate-y-px disabled:cursor-not-allowed cursor-pointer select-none',
        VARIANTS[variant], SIZES[size], className)}
      data-variant={variant}
      data-magnetic={variant === 'primary' || variant === 'secondary' ? '' : undefined}
      data-sfx-hover={variant === 'primary' ? '' : undefined}
      aria-busy={loading || undefined}
      {...rest}
    >
      {loading ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : icon}
      {children}
    </button>
  )
})

export function Field({ label, hint, error, children, required, htmlFor, action, className }: {
  label?: ReactNode; hint?: ReactNode; error?: ReactNode; children: ReactNode; required?: boolean; htmlFor?: string; action?: ReactNode; className?: string
}) {
  // Link the label to its control: give a single child an id when it has none.
  // (Components that don't forward `id` simply ignore it.)
  const auto = useId()
  const single = isValidElement(children)
  const childId = single ? (children.props as { id?: string }).id : undefined
  const forId = htmlFor || childId || (single ? auto : undefined)
  const kids = single && !childId && !htmlFor ? cloneElement(children as ReactElement<{ id?: string }>, { id: auto }) : children
  return (
    <div className={className}>
      {label && (
        <div className="flex items-center justify-between gap-2">
          <label htmlFor={forId} className="label">
            {label}{required && <span className="text-bad ml-0.5" aria-hidden>*</span>}
          </label>
          {action}
        </div>
      )}
      {kids}
      {error ? <p className="mt-1 text-[12px] font-medium text-bad" role="alert">{error}</p>
        : hint ? <p className="mt-1 text-[12px] text-ink-3">{hint}</p> : null}
    </div>
  )
}

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement> & { invalid?: boolean }>(function Input(
  { className, invalid, ...rest }, ref,
) {
  return <input ref={ref} className={cn('input', invalid && 'border-bad focus:border-bad', className)} aria-invalid={invalid || undefined} {...rest} />
})

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(function Textarea({ className, ...rest }, ref) {
  return <textarea ref={ref} className={cn('input h-auto py-2 min-h-[84px] resize-y', className)} {...rest} />
})

export { Select } from './pick'

/** Which badge tones are drawn as solid, softly glowing chips (see area.css): a status has to be seen at a glance. */
const GLOW: Record<string, string | undefined> = { ok: 'ok', warn: 'warn', bad: 'crit', info: 'info', brand: 'brand' }
export function Badge({ tone = 'neutral', children, className, dot }: { tone?: 'neutral' | 'brand' | 'ok' | 'warn' | 'bad' | 'info' | 'navy'; children: ReactNode; className?: string; dot?: boolean }) {
  const tones = {
    neutral: 'bg-sunken text-ink-2 ring-line',
    brand: 'bg-brand-50 text-brand-700 ring-brand-500/25',
    ok: 'bg-ok/10 text-ok ring-ok/25',
    warn: 'bg-warn/10 text-warn ring-warn/25',
    bad: 'bg-bad/10 text-bad ring-bad/25',
    info: 'bg-info/10 text-info ring-info/25',
    navy: 'bg-navy-900 text-white ring-navy-900',
  }
  return (
    <span data-glow={GLOW[tone]} className={cn('chip ring-1 ring-inset whitespace-nowrap', tones[tone], className)}>
      {dot && <span className="h-1.5 w-1.5 rounded-full bg-current" aria-hidden />}
      {children}
    </span>
  )
}

export function Card({ children, className, ...rest }: { children: ReactNode; className?: string } & React.HTMLAttributes<HTMLDivElement>) {
  return <div className={cn('card', className)} {...rest}>{children}</div>
}

export function CardHeader({ title, description, action, icon }: { title: ReactNode; description?: ReactNode; action?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4 px-5 pt-4 pb-3">
      <div className="flex items-start gap-3 min-w-0">
        {icon && <div className="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-brand-50 text-brand-600">{icon}</div>}
        <div className="min-w-0">
          <h2 className="text-[15px] font-bold text-ink">{title}</h2>
          {description && <p className="text-[12.5px] text-ink-3 mt-0.5">{description}</p>}
        </div>
      </div>
      {action}
    </div>
  )
}

export function Spinner({ className }: { className?: string }) {
  return <Loader2 className={cn('h-4 w-4 animate-spin text-brand-600', className)} aria-label="Loading" />
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={cn('relative overflow-hidden rounded-md bg-sunken', className)}><div className="absolute inset-0 -translate-x-full animate-shimmer bg-gradient-to-r from-transparent via-white/40 dark:via-white/5 to-transparent" /></div>
}

export function Switch({ checked, onChange, label, disabled, id }: { checked: boolean; onChange: (v: boolean) => void; label?: ReactNode; disabled?: boolean; id?: string }) {
  const auto = useId()
  const sid = id || auto
  return (
    <label htmlFor={sid} className={cn('inline-flex items-center gap-2.5 cursor-pointer select-none', disabled && 'opacity-60 cursor-not-allowed')}>
      <button id={sid} type="button" role="switch" aria-checked={checked} disabled={disabled} onClick={() => onChange(!checked)}
        className={cn('relative h-6 w-11 shrink-0 rounded-full transition-colors duration-200', checked ? 'bg-brand-600' : 'bg-line-strong')}>
        <span className={cn('absolute top-0.5 left-0.5 h-5 w-5 rounded-full bg-white shadow transition-transform duration-200', checked && 'translate-x-5')} />
      </button>
      {label && <span className="text-[13.5px] text-ink">{label}</span>}
    </label>
  )
}

export function Segmented<T extends string>({ value, onChange, options, size = 'md', ariaLabel }: {
  value: T; onChange: (v: T) => void; options: { value: T; label: ReactNode; icon?: ReactNode }[]; size?: 'sm' | 'md'; ariaLabel?: string
}) {
  const id = useId()
  return (
    <div role="radiogroup" aria-label={ariaLabel} className="inline-flex rounded-xl bg-sunken p-1 ring-1 ring-inset ring-line">
      {options.map((o) => (
        <button key={o.value} type="button" role="radio" aria-checked={value === o.value} onClick={() => onChange(o.value)}
          className={cn('relative inline-flex items-center gap-1.5 rounded-lg font-semibold transition-colors duration-150 cursor-pointer',
            size === 'sm' ? 'h-7 px-2.5 text-[12.5px]' : 'h-8 px-3.5 text-[13.5px]',
            value === o.value ? 'text-ink' : 'text-ink-3 hover:text-ink')}>
          {/* the white pill slides to the chosen option */}
          {value === o.value && <motion.span layoutId={`seg-${id}`} className="absolute inset-0 rounded-lg bg-surface shadow-card ring-1 ring-line/60" transition={{ duration: 0.22, ease: EASE }} />}
          <span className="relative inline-flex items-center gap-1.5">{o.icon}{o.label}</span>
        </button>
      ))}
    </div>
  )
}

export function Tabs<T extends string>({ value, onChange, tabs }: { value: T; onChange: (v: T) => void; tabs: { value: T; label: ReactNode; count?: number }[] }) {
  const id = useId()
  return (
    <div role="tablist" className="flex gap-1 border-b border-line overflow-x-auto scroll-thin">
      {tabs.map((t) => (
        <button key={t.value} role="tab" aria-selected={value === t.value} onClick={() => onChange(t.value)}
          className={cn('relative -mb-px whitespace-nowrap px-3.5 py-2.5 text-[13.5px] font-semibold transition-colors cursor-pointer',
            value === t.value ? 'text-brand-600 dark:text-brand-400' : 'text-ink-3 hover:text-ink')}>
          {t.label}
          {t.count !== undefined && <span className={cn('ml-1.5 rounded-full px-1.5 py-px text-[12px] tabular', value === t.value ? 'bg-brand-50 text-brand-700' : 'bg-sunken text-ink-3')}>{t.count}</span>}
          {value === t.value && <motion.span layoutId={`tab-${id}`} className="absolute inset-x-2 -bottom-px h-0.5 rounded-full bg-brand-600 dark:bg-brand-400" transition={{ duration: 0.22, ease: EASE }} />}
        </button>
      ))}
    </div>
  )
}

export function EmptyState({ icon, title, body, action }: { icon?: ReactNode; title: ReactNode; body?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center text-center px-6 py-14">
      {icon && <div className="mb-3 grid h-12 w-12 place-items-center rounded-2xl bg-brand-50 text-brand-600">{icon}</div>}
      <h2 className="text-[15px] font-bold text-ink">{title}</h2>
      {body && <p className="mt-1 max-w-md text-[13px] text-ink-3">{body}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="inline-flex h-5 min-w-5 items-center justify-center rounded border border-line bg-sunken px-1 font-sans text-[12px] font-semibold text-ink-3">{children}</kbd>
}

export function Tip({ text, children }: { text: string; children: ReactNode }) {
  return (
    <span className="group relative inline-flex">
      {children}
      <span role="tooltip" className="pointer-events-none absolute bottom-full left-1/2 z-50 mb-2 w-max max-w-xs -translate-x-1/2 rounded-lg bg-navy-950 px-2.5 py-1.5 text-[12px] font-medium text-white opacity-0 shadow-lift transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100">
        {text}
      </span>
    </span>
  )
}
