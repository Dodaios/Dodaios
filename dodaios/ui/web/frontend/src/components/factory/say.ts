/** The translator a Factory screen is handed: a locale key and its values. */
export type Say = (key: string, vars?: Record<string, string | number>) => string;
