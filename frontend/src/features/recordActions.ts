export const recordActions = {
  agar: {
    label: 'Create agar plate',
    href: '#/agar?create=from',
    art: 'plate',
    title: 'Agar',
  },
  liquid: {
    label: 'Create liquid culture jar',
    href: '#/liquid-culture?create=from',
    art: 'liquid',
    title: 'Liquid Culture',
  },
  spawn: {
    label: 'Create spawn bag / container',
    href: '#/spawn?create=from',
    art: 'grain',
    title: 'Spawn',
  },
  fruiting: {
    label: 'Create fruiting container',
    href: '#/grows?create=container',
    art: 'fruiting',
    title: 'Fruiting Containers',
  },
} as const;

