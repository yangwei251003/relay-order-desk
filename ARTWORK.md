# 订阅商城图标

商城的视觉素材来自项目委托方提供的九张参考图。下表按参考图在原始需求中的先后顺序编号。图标用于区分独立商城内的商品和交互状态。品牌、标识和参考素材的权利归原权利人，本项目的代码许可不授予商标使用权。发布和再分发前请核实相关授权。

| 网页资源 | 来源与处理 | 展示位置 |
| --- | --- | --- |
| [glass.webp](site/glass.webp) | 第 1、4、6 张组合，用内置 ImageGen 重绘为透明玻璃图标 | Plus 订阅卡 |
| [onyx.webp](site/onyx.webp) | 第 7、6 张组合，用内置 ImageGen 去除棋盘格背景并重绘渐变金属细边 | 套餐说明、灰度 Pro 500 |
| [outline.webp](site/outline.webp)、[duo.webp](site/duo.webp)、[solid.webp](site/solid.webp) | 第 9、5、8 张的透明小图 | Go、Pro 100、Pro 200 |
| [sky.webp](site/sky.webp) | 第 4 张的透明小图 | Plus、授权说明 |
| [cloud.webp](site/cloud.webp) | 第 2 张的透明小图 | 常见问题、售后检查 |
| [sun.webp](site/sun.webp) | 第 3 张的透明小图 | 提交成功、订阅生效 |

六张原有的透明小图按 100 × 100 像素进行无损 WebP 编码。两张 ImageGen 原图以透明 PNG 输出，网页副本缩小并转成 WebP。附带的 SVG 仅绘制背景线条、星光与渐变，标题、交互按钮和其他文字由网页呈现。图标样式用于本店区分商品，不代表服务方给不同套餐分配的正式标志。

## 生成提示词

### 玻璃图标

Use case: compositing. Deliver just ONE isolated icon for a subscription card on a vivid deep cobalt website. The first image is a contact sheet of variants. Use ONLY the exquisite glass icon at top right as the material reference, not its background, labels or any other items. Image 2 is the palette and sparkle reference. Use image 3's inner white-space six-way interwoven ChatGPT knot as precise geometry reference. Drop the entire outer circular rainbow frame. Render one freestanding interwoven knot made of 6 continuous transparent heavy blown glass ribbons, front view, symmetrical. Keep the correct orientation, six overlapping lobes, true open hexagonal hole, interwoven cutouts between ribbons, broad strokes. Accurately preserve the ChatGPT knot silhouette. Make the dimensional polished beveled glass look tactile and exquisite like a premium OS icon. Luminous translucent milky white and bright ice-cyan as the dominant colors, selective vivid periwinkle and subtle violet iridescent light shifting along the sides, internal reflections and tiny pinpoint glints on the glass edges. Strong white rim highlights for great separation on a dark blue backing. No green, no rainbow frame, no solid fill, no pedestal, no extraneous floating shapes, no scenery, no text, no numbers, no label, no white square, no app icon background or checkerboard. Only the knot on a TRUE alpha transparent canvas including through the negative spaces, with clean sharp alpha edges and no projection shadow. Square image, occupy 88% of the frame, fully contained and centered, no clipping.

### 黑色圆徽

Use case: compositing. Produce one crisp standalone round icon, isolated on true alpha transparency. Image 1 is the edit target, a flat round black button with a WHITE interwoven ChatGPT mark. Remove every trace of the fake grey and white checkerboard around its outside and leave a perfectly smooth anti-aliased circular silhouette. Keep the exact geometry and original orientation of the six-lobed knot and the central negative space. Keep the white mark perfectly legible, centered, filling about 68% of the black disc. Image 2 supplies ONLY the rainbow rim reference. Put ONE very slender polished holographic rim in pastel spectral colors at the outermost edge of the button, subtle real metallic highlights, silver-lilac, blue, teal and a hint of peach along the lower edge. Make a precise premium black enamel medallion seen straight-on orthographically, no tilt, perfectly round, charcoal-black face, bright white flat ink, graphic and minimal at icon scale. No other objects, no text, no drop shadow, no stars, no card, no texture, no backdrop, absolutely no white square, no fake checkerboard. Full icon with 4 percent margin on all sides, centered square PNG, outside of disc completely transparent.
