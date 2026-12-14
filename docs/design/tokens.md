# Dongino design tokens (from the project's Stitch design system, 2026-11-24)

Source of truth for the app theme in E0.5. Mockup numbers/formulas are illustrative only.

- RTL first (`fa`), light theme primary, full dark theme.
- Style: tonal surface layering, 20px cards, pill buttons, no heavy shadows, no blur.
- `secondary` (emerald) = credits/settled; `error` = debts/overdue.
- Amounts use tabular figures, Persian digits, comma separators, unit «تومان».

## Colors

| token | light | dark |
| --- | --- | --- |
| primary | #432A1E | #E6BEAD |
| on-primary | #FFFFFF | #432A1F |
| primary-container | #5C4033 | #5C4033 |
| on-primary-container | #FFFFFF | #FFEDE6 |
| secondary | #0F5238 | #88D6AF |
| on-secondary | #FFFFFF | #003824 |
| secondary-container | #A9D3BC | #005F3F |
| on-secondary-container | #002A1A | #BEFFDB |
| tertiary | #1B3434 | #B0CCCB |
| on-tertiary | #FFFFFF | #1B3435 |
| tertiary-container | #324B4B | #324B4B |
| on-tertiary-container | #CCE8E7 | #DAF6F6 |
| error | #BA1A1A | #FFB4AB |
| on-error | #FFFFFF | #690005 |
| error-container | #FFDAD6 | #93000A |
| on-error-container | #410002 | #FFDAD6 |
| surface | #FFF8F6 | #161312 |
| surface-dim | #E0D8D6 | #161312 |
| surface-bright | #FFF8F6 | #3C3837 |
| surface-container-lowest | #FFFFFF | #100E0C |
| surface-container-low | #FAF2EF | #1E1B1A |
| surface-container | #F4ECEA | #221F1E |
| surface-container-high | #EFE6E4 | #2D2928 |
| surface-container-highest | #E9E1DE | #383432 |
| on-surface | #1E1B1A | #E9E1DE |
| on-surface-variant | #504440 | #D4C3BD |
| outline | #82746F | #9C8E88 |
| outline-variant | #D4C3BD | #504440 |
| inverse-surface | #33302E | #E9E1DE |
| inverse-on-surface | #F7EFEC | #33302E |
| inverse-primary | #E6BEAD | #765749 |

## Skins

`classic` is the table above. `yalda` (25 Azar to 3 Dey, or picked in the profile) swaps the
primary, tertiary, surface and outline colours and adds drawn artwork; `secondary*` and `error*`
never change between skins. Values: `app/lib/theme/app_colors.dart` and `yalda_art.dart`.

## Typography (size/line-height px, weight)

| role | family | size | line | weight |
| --- | --- | --- | --- | --- |
| display-lg | IBM Plex Sans Arabic | 36 | 44 | 700 |
| display-lg-mobile (displayMedium) | IBM Plex Sans Arabic | 28 | 36 | 700 |
| headline-lg | IBM Plex Sans Arabic | 24 | 32 | 700 |
| headline-md | IBM Plex Sans Arabic | 20 | 28 | 600 |
| title-md | IBM Plex Sans Arabic | 16 | 24 | 600 |
| body-md | Vazirmatn | 14 | 22 | 400 |
| body-sm | Vazirmatn | 12 | 18 | 400 |
| label-lg | Vazirmatn | 14 | 20 | 600 |
| label-sm | Vazirmatn | 11 | 16 | 500 |

## Spacing
xs 4, sm 8, md 12, lg 16, xl 24, section 24, page-margin 16.

## Radius
sm 6, md 12 (default), lg 16, xl 20, full 9999.

## Motion
state-change 100ms ease-out; surface-enter 220ms cubic-bezier(0.2,0,0,1); surface-exit 150ms
cubic-bezier(0.3,0,1,1). Respect reduced motion.

## Navigation
Bottom navigation bar 72px + safe area, three destinations: دورهمی‌ها / تسویه و صندوق / پروفایل,
central floating action button («دورهمی جدید»).

## Terms
دورهمی/برنامه (event), دونگ (share), مادرخرج (main payer), صندوق (fund), ضریب (weight),
تسویه (settlement), طلبکار/بدهکار (creditor/debtor). Action labels verb-first.
