import 'dart:math';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../api/api_error.dart';
import '../../api/group_models.dart';
import '../../billing/billing_providers.dart';
import '../../billing/gift_providers.dart';
import '../../core/formatting.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../groups/group_services.dart';
import '../groups/group_widgets.dart';
import '../profile/profile_widgets.dart';
import 'fal_access.dart';
import 'fal_deck.dart';
import 'fal_frame.dart';
import 'fal_providers.dart';
import 'fal_share.dart';
import 'hafez.dart';

/// Hafez fal: make a wish, turn the page, read the ghazal and a short reading
/// of it. Works without a network once open. The screen is a themed scene
/// (lapis, gold, ivory) that stays the same in light and dark mode.
class FalScreen extends ConsumerWidget {
  const FalScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final access = ref.watch(falAccessProvider);
    final Widget body = switch (access.value) {
      FalAccess.open => const _FalBody(),
      FalAccess.locked => const _FalLocked(),
      null =>
        access.hasError
            ? const _FalBody()
            : const Center(child: CircularProgressIndicator()),
    };
    return Theme(
      data: _falTheme(Theme.of(context)),
      child: Scaffold(
        appBar: AppBar(title: Text(l10n.falTitle)),
        body: SafeArea(child: body),
      ),
    );
  }
}

ThemeData _falTheme(ThemeData base) {
  final scheme = base.colorScheme.copyWith(
    brightness: Brightness.dark,
    primary: falGold,
    onPrimary: falLapis,
    surface: falLapis,
    onSurface: falIvory,
    onSurfaceVariant: falIvory.withValues(alpha: 0.78),
    outline: falGold.withValues(alpha: 0.7),
    outlineVariant: falGold.withValues(alpha: 0.35),
    surfaceContainer: falLapisDeep,
  );
  return base.copyWith(
    brightness: Brightness.dark,
    colorScheme: scheme,
    scaffoldBackgroundColor: falLapis,
    canvasColor: falLapis,
    appBarTheme: base.appBarTheme.copyWith(
      backgroundColor: falLapis,
      foregroundColor: falIvory,
      surfaceTintColor: Colors.transparent,
      systemOverlayStyle: SystemUiOverlayStyle.light,
    ),
    textTheme: base.textTheme.apply(bodyColor: falIvory, displayColor: falIvory),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        foregroundColor: falGold,
        side: BorderSide(color: falGold.withValues(alpha: 0.7)),
      ),
    ),
    textButtonTheme: TextButtonThemeData(
      style: TextButton.styleFrom(foregroundColor: falIvory),
    ),
  );
}

/// The closed state: the way to the purchase or to a gift code.
class _FalLocked extends ConsumerWidget {
  const _FalLocked();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final supported = ref.watch(billingClientProvider).supported;
    final groupId = ref.watch(currentGroupProvider.select((g) => g?.id));
    final giftEntry = groupId != null && ref.watch(giftEntryProvider(groupId));
    return Center(
      child: SingleChildScrollView(
        padding: EdgeInsets.all(tokens.pageMargin),
        child: Column(
          key: const Key('fal-locked'),
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(AppIcons.lock, size: 40, color: scheme.onSurfaceVariant),
            SizedBox(height: tokens.spaceMd),
            Text(
              l10n.falLockedTitle,
              textAlign: TextAlign.center,
              style: AppTypography.titleMd,
            ),
            SizedBox(height: tokens.spaceSm),
            Text(
              l10n.falLockedBody,
              textAlign: TextAlign.center,
              style: AppTypography.bodyMd.copyWith(
                color: scheme.onSurfaceVariant,
              ),
            ),
            SizedBox(height: tokens.spaceLg),
            if (supported)
              FilledButton(
                key: const Key('fal-unlock'),
                onPressed: () => context.push(AppRoutes.profileBilling),
                child: Text(l10n.chatGateUnlock),
              ),
            if (giftEntry) ...[
              SizedBox(height: tokens.spaceSm),
              OutlinedButton.icon(
                key: const Key('fal-gift'),
                onPressed: () => context.push(AppRoutes.groupGift),
                icon: const Icon(AppIcons.gift),
                label: Text(l10n.giftCodeAction),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

const _turnDuration = Duration(milliseconds: 700);

class _FalBody extends ConsumerStatefulWidget {
  const _FalBody();

  @override
  ConsumerState<_FalBody> createState() => _FalBodyState();
}

class _FalBodyState extends ConsumerState<_FalBody>
    with SingleTickerProviderStateMixin {
  late final AnimationController _turn = AnimationController(vsync: this);

  /// The poem on the page now; null while the wish page shows.
  FalPoem? _poem;

  /// The poem the page is turning to.
  FalPoem? _incoming;

  /// Who the fal is for; a title only, never stored.
  String? _forName;

  /// The couplets whose meaning is open on the page now.
  final Set<int> _openCouplets = {};

  /// The ids shown in this round: read once, then kept here, so a phone whose
  /// storage fails still does not repeat a poem while the screen is open.
  List<String>? _shown;
  bool _busy = false;

  @override
  void dispose() {
    _turn.dispose();
    super.dispose();
  }

  Future<void> _draw(List<FalPoem> poems) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      final store = ref.read(falStoreProvider);
      final shown = _shown ??= await store.readShown();
      if (!mounted) return;
      final pick = pickFal(
        ids: [for (final p in poems) p.id],
        shown: shown,
        random: ref.read(falRandomProvider),
      );
      _shown = pick.shown;
      await store.writeShown(pick.shown);
      if (!mounted) return;
      final poem = poems.firstWhere((p) => p.id == pick.id);
      final duration = AppMotion.resolve(context, _turnDuration);
      if (duration == Duration.zero) {
        setState(() {
          _poem = poem;
          _openCouplets.clear();
        });
        return;
      }
      setState(() => _incoming = poem);
      _turn.duration = duration;
      await _turn.forward(from: 0);
      if (!mounted) return;
      setState(() {
        _poem = poem;
        _incoming = null;
        _openCouplets.clear();
      });
      _turn.value = 0;
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _pickPerson() async {
    final group = ref.read(currentGroupProvider);
    if (group == null) return;
    final List<Person> people;
    try {
      people = await ref.read(groupsApiProvider).people(group.id);
    } on ApiException catch (e) {
      if (mounted) showApiError(context, e);
      return;
    }
    if (!mounted) return;
    // A record, so that "everyone" differs from closing the sheet.
    final choice = await showModalBottomSheet<({String? name})>(
      context: context,
      showDragHandle: true,
      isScrollControlled: true,
      builder: (context) => _PeopleSheet(
        people: [
          for (final person in people)
            if (!person.isDeleted) person,
        ],
      ),
    );
    if (choice != null && mounted) setState(() => _forName = choice.name);
  }

  String _text(AppLocalizations l10n, FalPoem poem) => falShareText(
    heading: l10n.falShareHeading(toPersianDigits('${poem.number}')),
    forLine: _forName == null ? null : l10n.falForTitle(_forName!),
    poem: poem,
  );

  Future<void> _shareText(FalPoem poem) async {
    final text = _text(AppLocalizations.of(context), poem);
    try {
      await ref.read(shareTextProvider)(text);
    } on Exception {
      // The share sheet is the platform's; nothing to show here.
    }
  }

  /// The fal as a picture; when the picture cannot be made or handed over,
  /// the text is shared instead.
  Future<void> _shareImage(FalPoem poem) async {
    final l10n = AppLocalizations.of(context);
    final text = _text(l10n, poem);
    final name = _forName;
    setState(() => _busy = true);
    try {
      ui.Image? frame;
      try {
        frame = await ref
            .read(falFrameProvider.future)
            .timeout(const Duration(seconds: 3));
      } on Object {
        frame = null; // the card then has a plain border
      }
      if (!mounted) return;
      final card = FalShareCard(
        poem: poem,
        heading: l10n.falTitle,
        forLine: name == null ? null : l10n.falForTitle(name),
        meaningTitle: l10n.falMeaningTitle,
        footer: l10n.falShareFooter,
        image: frame,
      );
      final png = await ref.read(falCaptureProvider)(context, card);
      await ref.read(shareImageProvider)(png, text);
    } on Object {
      if (mounted) await _shareText(poem);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final poems = ref.watch(falPoemsProvider);
    final list = poems.value;
    if (list == null) {
      if (poems.hasError) {
        return Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(l10n.falLoadFailed, key: const Key('fal-load-failed')),
              TextButton(
                onPressed: () => ref.invalidate(falPoemsProvider),
                child: Text(l10n.retryButton),
              ),
            ],
          ),
        );
      }
      return const Center(child: CircularProgressIndicator());
    }
    final name = _forName;
    final current = _poem;
    return SingleChildScrollView(
      padding: EdgeInsets.all(tokens.pageMargin),
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 560),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const _AuthorSelector(),
              SizedBox(height: tokens.spaceMd),
              if (name != null) ...[
                Text(
                  l10n.falForTitle(name),
                  key: const Key('fal-for-title'),
                  textAlign: TextAlign.center,
                  style: AppTypography.titleMd.copyWith(color: falGold),
                ),
                SizedBox(height: tokens.spaceMd),
              ],
              _page(context, list),
              if (current != null) ..._readings(context, current),
              SizedBox(height: tokens.spaceLg),
              Wrap(
                alignment: WrapAlignment.center,
                spacing: tokens.spaceSm,
                runSpacing: tokens.spaceSm,
                children: [
                  if (current != null) ...[
                    FilledButton.icon(
                      key: const Key('fal-new'),
                      onPressed: _busy ? null : () => _draw(list),
                      icon: const Icon(Icons.refresh),
                      label: Text(l10n.falNewButton),
                    ),
                    OutlinedButton.icon(
                      key: const Key('fal-share'),
                      onPressed: _busy ? null : () => _shareImage(current),
                      icon: const Icon(AppIcons.share),
                      label: Text(l10n.falShareButton),
                    ),
                  ],
                  OutlinedButton.icon(
                    key: const Key('fal-for'),
                    onPressed: _busy ? null : _pickPerson,
                    icon: const Icon(AppIcons.group),
                    label: Text(l10n.falForGroupButton),
                  ),
                ],
              ),
              if (current != null)
                Center(
                  child: TextButton(
                    key: const Key('fal-share-text'),
                    onPressed: _busy ? null : () => _shareText(current),
                    child: Text(
                      l10n.falShareTextButton,
                      style: AppTypography.bodySm,
                    ),
                  ),
                ),
              SizedBox(height: tokens.spaceMd),
              Text(
                l10n.falDisclaimer,
                key: const Key('fal-disclaimer'),
                textAlign: TextAlign.center,
                style: AppTypography.bodySm.copyWith(
                  color: scheme.onSurfaceVariant,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  /// The three readings under the page: the hint to tap a couplet, the
  /// reading for the person, and Ganjoor's meaning of the ghazal. A part whose
  /// data is missing is left out.
  List<Widget> _readings(BuildContext context, FalPoem poem) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final scheme = Theme.of(context).colorScheme;
    final summary = poem.summary;
    final url = poem.sourceUrl;
    final hasCouplets = poem.coupletMeanings?.any((m) => m.isNotEmpty) ?? false;
    return [
      if (hasCouplets) ...[
        SizedBox(height: tokens.spaceSm),
        Text(
          l10n.falCoupletHint,
          key: const Key('fal-couplet-hint'),
          textAlign: TextAlign.center,
          style: AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant),
        ),
      ],
      SizedBox(height: tokens.spaceLg),
      _Section(
        title: l10n.falMeaningTitle,
        child: Text(
          poem.meaning,
          key: const Key('fal-meaning'),
          textAlign: TextAlign.center,
          style: AppTypography.bodyMd.copyWith(height: 1.8),
        ),
      ),
      if (summary != null) ...[
        SizedBox(height: tokens.spaceMd),
        _Section(
          title: l10n.falSummaryTitle,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                summary,
                key: const Key('fal-summary'),
                textAlign: TextAlign.center,
                style: AppTypography.bodyMd.copyWith(height: 1.8),
              ),
              SizedBox(height: tokens.spaceSm),
              Text(
                poem.summaryByAi
                    ? l10n.falSummaryByAi
                    : l10n.falSummaryByUsers,
                key: const Key('fal-summary-by'),
                textAlign: TextAlign.center,
                style: AppTypography.bodySm.copyWith(
                  color: scheme.onSurfaceVariant,
                ),
              ),
              if (url != null && url.startsWith('/'))
                Center(
                  child: TextButton(
                    key: const Key('fal-source-link'),
                    onPressed: () =>
                        ref.read(openLinkProvider)(Uri.https('ganjoor.net', url)),
                    child: Directionality(
                      textDirection: TextDirection.ltr,
                      child: Text(
                        l10n.falSourceLink(url),
                        style: AppTypography.bodySm.copyWith(
                          color: falGold,
                          decoration: TextDecoration.underline,
                          decorationColor: falGold,
                        ),
                      ),
                    ),
                  ),
                ),
            ],
          ),
        ),
      ],
    ];
  }

  /// The page, folding around its spine (the start edge) when it turns.
  Widget _page(BuildContext context, List<FalPoem> poems) {
    final frame = ref.watch(falFrameProvider).value;
    return AnimatedBuilder(
      animation: _turn,
      builder: (context, _) {
        final incoming = _incoming;
        final t = _turn.value;
        final turning = incoming != null;
        final poem = turning && t >= 0.5 ? incoming : _poem;
        final angle = !turning ? 0.0 : (t < 0.5 ? t : t - 1) * pi;
        return Transform(
          alignment: AlignmentDirectional.centerStart,
          transform: Matrix4.identity()
            ..setEntry(3, 2, 0.001)
            ..rotateY(angle),
          child: poem == null
              ? _WishPage(
                  image: frame,
                  onDraw: _busy ? null : () => _draw(poems),
                )
              : _PoemPage(
                  poem: poem,
                  image: frame,
                  open: _openCouplets,
                  onToggle: (i) => setState(() {
                    if (!_openCouplets.add(i)) _openCouplets.remove(i);
                  }),
                ),
        );
      },
    );
  }
}

/// «حافظ» | «ایرج میرزا»: the second one is the adult fal, still closed.
class _AuthorSelector extends StatelessWidget {
  const _AuthorSelector();

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Wrap(
      alignment: WrapAlignment.center,
      crossAxisAlignment: WrapCrossAlignment.center,
      spacing: tokens.spaceSm,
      runSpacing: tokens.spaceSm,
      children: [
        Container(
          key: const Key('fal-author-hafez'),
          padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 8),
          decoration: BoxDecoration(
            color: falGold,
            borderRadius: BorderRadius.circular(20),
          ),
          child: Text(
            l10n.falAuthorHafez,
            style: AppTypography.labelLg.copyWith(color: falLapis),
          ),
        ),
        Semantics(
          label: l10n.falIrajTileLabel,
          button: true,
          excludeSemantics: true,
          onTap: () => showMessage(context, l10n.falIrajSoon),
          child: GestureDetector(
            key: const Key('fal-author-iraj'),
            behavior: HitTestBehavior.opaque,
            onTap: () => showMessage(context, l10n.falIrajSoon),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
              decoration: BoxDecoration(
                border: Border.all(color: falGold.withValues(alpha: 0.5)),
                borderRadius: BorderRadius.circular(20),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(
                    l10n.falAuthorIraj,
                    style: AppTypography.labelLg.copyWith(
                      color: falIvory.withValues(alpha: 0.6),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Container(
                    key: const Key('fal-iraj-badge'),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 8,
                      vertical: 2,
                    ),
                    decoration: BoxDecoration(
                      color: const Color(0xCC1E1410),
                      borderRadius: BorderRadius.circular(12),
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(
                          l10n.gamesAdultBadge,
                          style: AppTypography.labelLg.copyWith(
                            color: Colors.white,
                            fontSize: 12,
                          ),
                        ),
                        const SizedBox(width: 3),
                        const Icon(
                          Icons.lock_outline,
                          size: 13,
                          color: Colors.white,
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ],
    );
  }
}

/// A reading under the page: a title and its text on a soft ivory panel.
class _Section extends StatelessWidget {
  const _Section({required this.title, required this.child});

  final String title;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return DecoratedBox(
      decoration: BoxDecoration(
        color: falIvory.withValues(alpha: 0.07),
        border: Border.all(color: falGold.withValues(alpha: 0.35)),
        borderRadius: BorderRadius.circular(tokens.radiusLg),
      ),
      child: Padding(
        padding: EdgeInsets.all(tokens.spaceLg),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              title,
              textAlign: TextAlign.center,
              style: AppTypography.labelLg.copyWith(color: falGold),
            ),
            SizedBox(height: tokens.spaceSm),
            child,
          ],
        ),
      ),
    );
  }
}

class _WishPage extends StatelessWidget {
  const _WishPage({required this.onDraw, this.image});

  final VoidCallback? onDraw;
  final ui.Image? image;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return FalFrame(
      key: const Key('fal-wish'),
      image: image,
      minAspect: 1.1,
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          const Icon(AppIcons.events, size: 48, color: falGold),
          SizedBox(height: tokens.spaceLg),
          Text(
            l10n.falWishLine,
            textAlign: TextAlign.center,
            style: AppTypography.headlineMd.copyWith(color: falInk),
          ),
          SizedBox(height: tokens.spaceXl),
          FilledButton(
            key: const Key('fal-draw'),
            onPressed: onDraw,
            child: Text(l10n.falDrawButton),
          ),
        ],
      ),
    );
  }
}

class _PoemPage extends StatelessWidget {
  const _PoemPage({
    required this.poem,
    required this.open,
    required this.onToggle,
    this.image,
  });

  final FalPoem poem;
  final ui.Image? image;
  final Set<int> open;
  final void Function(int index) onToggle;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return FalFrame(
      key: const Key('fal-poem'),
      image: image,
      minAspect: 1.1,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            l10n.falPoemNumber(toPersianDigits('${poem.number}')),
            key: const Key('fal-poem-number'),
            textAlign: TextAlign.center,
            style: AppTypography.labelLg.copyWith(color: falInkMuted),
          ),
          SizedBox(height: tokens.spaceSm),
          FalVerses(
            poem: poem,
            fontSize: 16,
            expanded: open,
            onToggle: onToggle,
            aiTag: l10n.falAiTag,
          ),
        ],
      ),
    );
  }
}

class _PeopleSheet extends StatelessWidget {
  const _PeopleSheet({required this.people});

  final List<Person> people;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return SafeArea(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: EdgeInsets.symmetric(horizontal: tokens.pageMargin),
            child: Text(l10n.falForSheetTitle, style: AppTypography.titleMd),
          ),
          SizedBox(height: tokens.spaceSm),
          Flexible(
            child: ListView(
              shrinkWrap: true,
              children: [
                ListTile(
                  key: const Key('fal-person-everyone'),
                  title: Text(l10n.falForEveryone),
                  onTap: () => Navigator.of(context).pop((name: null)),
                ),
                for (final person in people)
                  ListTile(
                    key: Key('fal-person-${person.id}'),
                    title: Text(personName(l10n, person)),
                    onTap: () => Navigator.of(
                      context,
                    ).pop((name: personName(l10n, person))),
                  ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
