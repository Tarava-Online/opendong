import 'dart:math';

import 'package:flutter/material.dart';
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
import 'fal_providers.dart';
import 'hafez.dart';

/// Hafez fal: make a wish, turn the page, read the ghazal and a short reading
/// of it. Works without a network once open.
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
    return Scaffold(
      appBar: AppBar(title: Text(l10n.falTitle)),
      body: SafeArea(child: body),
    );
  }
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
        setState(() => _poem = poem);
        return;
      }
      setState(() => _incoming = poem);
      _turn.duration = duration;
      await _turn.forward(from: 0);
      if (!mounted) return;
      setState(() {
        _poem = poem;
        _incoming = null;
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

  Future<void> _share(FalPoem poem) async {
    final l10n = AppLocalizations.of(context);
    final name = _forName;
    final text = falShareText(
      heading: l10n.falShareHeading(toPersianDigits('${poem.number}')),
      forLine: name == null ? null : l10n.falForTitle(name),
      poem: poem,
    );
    try {
      await ref.read(shareTextProvider)(text);
    } on Exception {
      // The share sheet is the platform's; nothing to show here.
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
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (name != null) ...[
            Text(
              l10n.falForTitle(name),
              key: const Key('fal-for-title'),
              textAlign: TextAlign.center,
              style: AppTypography.titleMd,
            ),
            SizedBox(height: tokens.spaceMd),
          ],
          _page(context, list),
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
                  onPressed: _busy ? null : () => _share(current),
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
          SizedBox(height: tokens.spaceLg),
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
    );
  }

  /// The page, folding around its spine (the start edge) when it turns.
  Widget _page(BuildContext context, List<FalPoem> poems) {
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
              ? _WishPage(onDraw: _busy ? null : () => _draw(poems))
              : _PoemPage(poem: poem),
        );
      },
    );
  }
}

/// A page with a calm border: the colours come from the theme, so a seasonal
/// skin changes them without any code here.
class _PageSurface extends StatelessWidget {
  const _PageSurface({required this.child, super.key});

  final Widget child;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return DecoratedBox(
      decoration: BoxDecoration(
        color: scheme.surfaceContainer,
        border: Border.all(color: scheme.outlineVariant),
        borderRadius: BorderRadius.circular(tokens.radiusLg),
      ),
      child: Padding(padding: EdgeInsets.all(tokens.spaceLg), child: child),
    );
  }
}

class _WishPage extends StatelessWidget {
  const _WishPage({required this.onDraw});

  final VoidCallback? onDraw;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return _PageSurface(
      key: const Key('fal-wish'),
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 240),
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(AppIcons.events, size: 48, color: scheme.primary),
            SizedBox(height: tokens.spaceLg),
            Text(
              l10n.falWishLine,
              textAlign: TextAlign.center,
              style: AppTypography.headlineMd,
            ),
            SizedBox(height: tokens.spaceXl),
            FilledButton(
              key: const Key('fal-draw'),
              onPressed: onDraw,
              child: Text(l10n.falDrawButton),
            ),
          ],
        ),
      ),
    );
  }
}

class _PoemPage extends StatelessWidget {
  const _PoemPage({required this.poem});

  final FalPoem poem;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final verseStyle = AppTypography.bodyMd.copyWith(fontSize: 16, height: 1.9);
    return _PageSurface(
      key: const Key('fal-poem'),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            l10n.falPoemNumber(toPersianDigits('${poem.number}')),
            key: const Key('fal-poem-number'),
            textAlign: TextAlign.center,
            style: AppTypography.labelLg.copyWith(
              color: scheme.onSurfaceVariant,
            ),
          ),
          SizedBox(height: tokens.spaceMd),
          LayoutBuilder(
            builder: (context, constraints) {
              final two = falTwoColumns(
                constraints.maxWidth,
                MediaQuery.textScalerOf(context).scale(1),
              );
              return Column(
                key: Key(two ? 'fal-two-columns' : 'fal-stacked'),
                children: [
                  for (final verse in poem.verses)
                    Padding(
                      padding: EdgeInsets.symmetric(vertical: tokens.spaceSm),
                      child: two
                          ? Row(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Expanded(
                                  child: Text(
                                    verse.first,
                                    textAlign: TextAlign.center,
                                    style: verseStyle,
                                  ),
                                ),
                                SizedBox(width: tokens.spaceLg),
                                Expanded(
                                  child: Text(
                                    verse.second,
                                    textAlign: TextAlign.center,
                                    style: verseStyle,
                                  ),
                                ),
                              ],
                            )
                          : Column(
                              children: [
                                Text(
                                  verse.first,
                                  textAlign: TextAlign.center,
                                  style: verseStyle,
                                ),
                                Text(
                                  verse.second,
                                  textAlign: TextAlign.center,
                                  style: verseStyle,
                                ),
                              ],
                            ),
                    ),
                ],
              );
            },
          ),
          Divider(height: tokens.spaceXl, color: scheme.outlineVariant),
          Text(
            l10n.falMeaningTitle,
            textAlign: TextAlign.center,
            style: AppTypography.labelLg.copyWith(
              color: scheme.onSurfaceVariant,
            ),
          ),
          SizedBox(height: tokens.spaceSm),
          Text(
            poem.meaning,
            key: const Key('fal-meaning'),
            textAlign: TextAlign.center,
            style: AppTypography.bodyMd,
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
