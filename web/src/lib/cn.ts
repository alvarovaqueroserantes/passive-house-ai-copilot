import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

/**
 * Join class names, letting a caller's utility win over the primitive's own.
 *
 * `clsx` flattens conditionals; `twMerge` resolves Tailwind conflicts by
 * precedence rather than by source order — so `<Button className="rounded-full">`
 * actually overrides the variant's `rounded-md` instead of both landing in the
 * attribute and the cascade picking whichever the stylesheet happened to define
 * last. Without it, every primitive would need an escape hatch prop per style it
 * sets.
 */
export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}
