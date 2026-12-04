/**
 * The primitive layer.
 *
 * Everything visual should come from here. The rule the design system already
 * stated — no hex in a component file — is widened by these: no raw px
 * spacing, no loose font size, no ad-hoc radius, no hand-rolled tone map.
 *
 * What each one replaces is recorded in its own file, with the count.
 */
export { Button, IconButton, buttonVariants } from "./Button";
export type { ButtonProps, IconButtonProps } from "./Button";

export { Input, Textarea, Select, Switch, Label } from "./Field";
export type { TextareaProps, SwitchProps } from "./Field";

export {
  Card,
  CardHeader,
  CardTitle,
  Eyebrow,
  Separator,
  cardVariants,
} from "./Surface";
export type { CardProps } from "./Surface";

export { Badge, badgeVariants } from "./Badge";
export type { BadgeProps } from "./Badge";

export { Spinner, Skeleton, SkeletonRows, EmptyState } from "./Feedback";
export type { SpinnerProps, EmptyStateProps } from "./Feedback";

export {
  Dialog,
  DialogTrigger,
  DialogClose,
  DialogContent,
  DialogTitle,
  DialogDescription,
  DrawerContent,
  Tooltip,
  TooltipProvider,
} from "./Overlay";
export type { DialogContentProps, DrawerContentProps } from "./Overlay";

export { TableScroll, Table, THead, TBody, TR, TH, TD } from "./Table";

export { Segmented } from "./Segmented";
export type { SegmentedProps, SegmentedOption } from "./Segmented";
