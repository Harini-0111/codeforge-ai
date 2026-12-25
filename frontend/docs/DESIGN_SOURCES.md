# CodeForge AI — Design & Motion Sources

This note records the evaluation of the four reference repositories for **Phase 4A** (frontend product experience), including licenses, adaptations, rejections, bundle impact, and reduced-motion behavior.

## Library Adoption Table

| Library | Candidate / Pattern | Source Inspected | License | Dependencies | Intended Use | Performance Risk | Decision |
|---|---|---|---|---|---|---|---|
| **GSAP** (`greensock/gsap` + `@gsap/react`) | Core tweens, `useGSAP()`, `gsap.matchMedia()` | Official GitHub README & `@gsap/react` license/docs | GreenSock Standard "No Charge" License (free for apps; restricts competing visual animation builders) | `gsap`, `@gsap/react` | Subtle workspace view entrance & CommandPalette dialog reveal | Low | **ADOPT** |
| **React Bits** (`DavidHDev/react-bits`) | `SpotlightCard` (JS + CSS variant) | `SpotlightCard.jsx` / `SpotlightCard.css` reference pattern | **MIT + Commons Clause** (review `LICENSE.md`; free for apps, restricts reselling as a standalone component library) | Zero extra deps (pure React + CSS) | Subtle hover radial highlight on Overview actions card | Very low | **ADAPT** |
| **React Bits** | `AnimatedContent` / `Dock` | Documentation & README | MIT + Commons Clause | Varies | Scroll/hero reveals / dock nav | Low–Moderate | **REJECT WITH REASON** (workspace reveals handled by GSAP; structured left sidebar suits developer workflows better than a floating dock) |
| **Lenis** (`darkroomengineering/lenis`) | `lenis/react` (`<ReactLenis>`) | `packages/react/README.md`, MIT license, `respectReducedMotion` docs | MIT License | `lenis` | Global smooth scrolling | Moderate (nested scroll conflict risk) | **REJECT WITH REASON** (multi-panel IDE-style layout relies on native scrolling for code textarea, review pane, and history lists) |
| **Vanta** (`tengbao/vanta`) | `NET`, `DOTS`, `WAVES`, `GLOBE` | Repository README, React cleanup & Three.js compatibility notes | MIT License | `vanta` + `three` (heavy WebGL) | Animated background | High (large bundle + continuous GPU loop) | **REJECT WITH REASON** (unnecessary GPU/battery load and bundle bloat in a developer code-review tool; replaced with static CSS dot-grid accent) |

## Attribution & Exact License Notes

> Note: The following summarizes inspected license metadata and text for engineering transparency and is not legal advice.

- **`SpotlightCard`** (`frontend/src/components/SpotlightCard.jsx` + `frontend/src/styles/SpotlightCard.css`) is adapted from [DavidHDev/react-bits](https://github.com/DavidHDev/react-bits) (`SpotlightCard`, JS + plain CSS variant). Inspected repository license (`LICENSE.md`): MIT + Commons Clause. Exact inspected restriction text:
  ```text
  Commons Clause Restriction

  You may use this Software, including for any commercial purpose, so long as you do not sell, sublicense, or redistribute the components themselves-whether alone, in a bundle, or as a ported version. The same restriction covers the React Bits tools (Background Studio, Texture Lab, Shape Magic, Center Stage, Sound Lab and any tools added later) and the sounds in the sound library. You may not sell, sublicense, or redistribute the tools or the sounds themselves, or offer the tools or a substantially similar copy of them as a hosted service-whether alone, in a bundle, or as a ported version.
  ```
  *Suitability assessment:* Using this adaptation inside CodeForge AI (personal project, public GitHub app repo, portfolio demo, or commercial app) appears permitted so long as CodeForge AI does not sell, sublicense, or redistribute `SpotlightCard` itself as a standalone component, bundle, or ported component library.
- **GSAP** — installed package metadata verified from `frontend/node_modules`:
  - `gsap@3.15.1`: `Standard 'no charge' license: https://gsap.com/standard-license`
  - `@gsap/react@2.1.2`: `SEE LICENSE AT https://gsap.com/standard-license`
  *(Prohibits building competing visual animation tools; free for application UI transitions.)*

## Reduced-Motion Behavior

- **GSAP (`AppShell.jsx`, `CommandPalette.jsx`):** Every tween is wrapped inside `gsap.matchMedia().add('(prefers-reduced-motion: no-preference)', ...)`. Users with `prefers-reduced-motion: reduce` receive immediate state transitions with no animation and full cleanup via `useGSAP()` + `mm.revert()`.
- **SpotlightCard (`SpotlightCard.css`):** The radial highlight pseudo-element is hidden under `@media (prefers-reduced-motion: reduce)`.
- **Global CSS (`index.css`):** Enforces minimal durations/transitions under `@media (prefers-reduced-motion: reduce)`.

## Dependencies Added in Phase 4A

- Runtime: `gsap`, `@gsap/react`
- Dev / testing: `vitest`, `@testing-library/react`, `@testing-library/jest-dom`, `@testing-library/user-event`, `jsdom`
- Rejected / not installed: `lenis`, `vanta`, `three`
