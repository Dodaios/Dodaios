import {
  BookOpen, Bot, Boxes, Brain, Bug, Calendar, Cloud, Code, CreditCard, Database, FileText, Flag, Flame,
  FlaskConical, GitBranch, Globe, Hammer, Heart, Image as ImageIcon, Key, Layers, Lightbulb, Lock,
  MessageCircle, Microscope, Music, Package, Palette, Puzzle, Rocket, Server, Shield, ShoppingCart, Sparkles,
  Star, Target, Terminal, Trophy, Wrench, Zap,
  type LucideIcon,
} from "lucide-react";
import type { ThreadGroup } from "@/lib/threadGroupsApi";
import type { CreateThreadGroupContract } from "@/schema/generated";
import { cn } from "@/lib/utils";
import { THREAD_GROUP_TINT } from "./threadGroupModel";

/** The icons the backend takes by name; one added there does not compile here until it is drawn. */
export type ThreadGroupIconName = NonNullable<CreateThreadGroupContract["icon"]>;

/** Every icon a group can carry, in the order the picker shows them. */
export const THREAD_GROUP_ICONS: Record<ThreadGroupIconName, LucideIcon> = {
  layers: Layers, rocket: Rocket, sparkles: Sparkles, zap: Zap,
  flame: Flame, star: Star, heart: Heart, target: Target,
  flag: Flag, trophy: Trophy, lightbulb: Lightbulb, brain: Brain,
  bot: Bot, code: Code, terminal: Terminal, bug: Bug,
  wrench: Wrench, hammer: Hammer, package: Package, boxes: Boxes,
  puzzle: Puzzle, "git-branch": GitBranch, database: Database, server: Server,
  cloud: Cloud, globe: Globe, shield: Shield, lock: Lock,
  key: Key, "credit-card": CreditCard, "shopping-cart": ShoppingCart, palette: Palette,
  image: ImageIcon, music: Music, "book-open": BookOpen, "file-text": FileText,
  "flask-conical": FlaskConical, microscope: Microscope, "message-circle": MessageCircle, calendar: Calendar,
};

/** Drawn for a group nobody picked an icon for, and wherever groups as such are meant. */
export const DEFAULT_THREAD_GROUP_ICON: ThreadGroupIconName = "layers";

/** A group's icon in its colour. Anything that is no icon's name is an emoji, which has its own colours. */
export function ThreadGroupIcon({ group, className }: { group: Pick<ThreadGroup, "icon" | "color">; className?: string }) {
  const name = group.icon || DEFAULT_THREAD_GROUP_ICON;
  if (!(name in THREAD_GROUP_ICONS)) {
    return <span aria-hidden data-icon={name} className={cn("flex h-4 w-4 shrink-0 items-center justify-center overflow-hidden text-sm leading-none", className)}>{name}</span>;
  }
  const Icon = THREAD_GROUP_ICONS[name as ThreadGroupIconName];
  return <Icon aria-hidden data-icon={name} className={cn("h-4 w-4 shrink-0", THREAD_GROUP_TINT[group.color], className)} strokeWidth={1.75} />;
}
