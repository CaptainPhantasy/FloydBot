# Readable type in both views

Visual keeps the supplied room artwork, card borders, and serif card names. Text keeps its plain lists and shared controls. Both use the same type scale and features.

At **100% Text scale**, supporting labels and controls are 14px, body text is 16px, intermediate labels are 18px, card names and section headings use 20–24px, and page headings stop at 28px. Decorative initials are larger; they are not information that must be read. Relative sizes follow the browser's preferred text size. The old saved size value 14 now represents 100%, so existing saved settings need no database migration.

Use **Appearance → Text scale** to enlarge all functional text together. Cards reflow into fewer columns rather than shrink their text. A card includes its controls within the same width. Card names wrap at spaces; a fallback handles exceptionally long unbroken names without losing content. Mission text and descriptions grow vertically. Recent conversations have fixed-size avatars and flexible text instead of stretched initials.

Reading surfaces choose a dark or light backdrop for the owner's chosen text color. Background images, application opacity, text opacity, color, blur, and collapsible sidebars remain adjustable. Low opacity or a deliberately small text scale can reduce readability; these choices are not blocked or silently raised. The default settings are the accessibility reference, not a promise about every possible combination of owner overrides.

## Verification scope

Live Chrome checks covered Visual and Text Home, the prompt editor at phone width, and model and connected-app settings. The final measured pass covers 100% and 200% text, 320 CSS-pixel reflow, whole-word card names, avatar sizing, and the four WCAG text-spacing overrides. Both rails were also exercised with enlarged text; the work area adapts to its own width.

The definitive contrast pass is `evidence/typography-system/contrast-validation.json`. It bounds an unknown photograph using both black and white and composites the actual ancestor surfaces and text. It intentionally stops before the body background in Visual: the fixed photograph paints above that background. Earlier exploratory observations remain in `browser-observations.json`; they include problems subsequently corrected and owner preference changes during testing. Those earlier measurements are not the final contrast acceptance result.

The final seven cases use the application's defaults of 88% panel opacity and 100% text opacity. Reference scale and opacity were applied only in disposable test tabs so the owner could continue adjusting another tab. The default screenshot also uses the default zero background blur. Temporary overrides and tabs were removed. No additional application service was started.

Minimum sampled text contrast was **5.66:1**, above 4.5:1. Normal reference text was 14–28px and doubled to 28–56px. The final sampled cases had no horizontal overflow, split card-name words, or contrast failures. This is a focused typography and layout check, not a complete audit of every WCAG criterion, screen, image of text, focus state, or possible customization.

The developer-only contrast sentence was removed from Appearance and verified absent in the owner's open app; its draft message was preserved. Measurements belong in these test results, not the product's settings copy.

Standards: [text contrast](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html), [text resizing](https://www.w3.org/WAI/WCAG22/Understanding/resize-text.html), [reflow](https://www.w3.org/WAI/WCAG22/Understanding/reflow.html), [text spacing](https://www.w3.org/WAI/WCAG22/Understanding/text-spacing.html).

Focused checks: `node tests/test_readability.cjs` and `node tests/test_markdown.cjs`. Browser observations and screenshots are saved alongside the read-only measurement source under `evidence/typography-system/`.
