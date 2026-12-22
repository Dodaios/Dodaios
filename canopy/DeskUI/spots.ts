/** The mounted editor answers where a character is. Nothing else is shared. */
export const spots: { locate: ((offset: number) => { x: number; y: number } | null) | null } = {
  locate: null,
};
