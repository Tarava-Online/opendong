import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../games/games_api.dart';
import '../../games/games_providers.dart';
import '../../games/iraj_models.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../games/adult_confirm_sheet.dart';
import '../games/games_text.dart';
import '../groups/group_services.dart';
import 'fal_author.dart';
import 'fal_frame.dart';
import 'fal_screen.dart';
import 'fal_share.dart';
import 'iraj_share.dart';

/// The adult fal: a poem of Iraj Mirza from the server, on the same
/// manuscript page as the Hafez fal. The poem lives in this screen's state
/// only; nothing of it is stored on the phone.
class IrajFalScreen extends ConsumerStatefulWidget {
  const IrajFalScreen({super.key});

  @override
  ConsumerState<IrajFalScreen> createState() => _IrajFalScreenState();
}

class _IrajFalScreenState extends ConsumerState<IrajFalScreen> {
  IrajPoem? _poem;
  GamesException? _error;
  bool _loading = true;
  bool _sharing = false;

  /// Bumped by every request; an older answer is dropped.
  int _request = 0;

  @override
  void initState() {
    super.initState();
    _load();
  }

  /// [asked]: the age sheet was already shown for this load, so a second
  /// `adult_confirmation_required` is an error, not another question.
  Future<void> _load({bool asked = false}) async {
    final groupId = ref.read(currentGroupProvider)?.id;
    if (groupId == null) return;
    final mine = ++_request;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final poem = await ref.read(gamesRepositoryProvider).irajFal(groupId);
      if (!mounted || mine != _request) return;
      setState(() {
        _poem = poem;
        _loading = false;
      });
    } on GamesException catch (e) {
      if (!mounted || mine != _request) return;
      if (e.code == GamesErrors.adultConfirmationRequired && !asked) {
        // Ask once, then fetch once more; a cancelled sheet leaves the error.
        if (await confirmAdultAge(context)) {
          if (mounted && mine == _request) return _load(asked: true);
          return;
        }
        if (!mounted || mine != _request) return;
      }
      setState(() {
        _poem = null;
        _error = e;
        _loading = false;
      });
    }
  }

  String _errorText(AppLocalizations l10n, GamesException e) => switch (e.code) {
    GamesErrors.levelNotAllowed => l10n.falIrajAdultsOnly,
    GamesErrors.adultConfirmationRequired => l10n.gamesErrorAdultConfirmation,
    GamesErrors.falUnavailable => l10n.falIrajSoon,
    _ => gamesErrorText(l10n, e),
  };

  Future<void> _share(IrajPoem poem) async {
    final l10n = AppLocalizations.of(context);
    final text = irajShareText(heading: l10n.falIrajTileLabel, poem: poem);
    setState(() => _sharing = true);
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
      final card = IrajShareCard(
        poem: poem,
        heading: l10n.falIrajTileLabel,
        footer: l10n.falIrajDisclaimer,
        image: frame,
      );
      final png = await ref.read(falCaptureProvider)(context, card);
      await ref.read(shareImageProvider)(png, text);
    } on Object {
      try {
        await ref.read(shareTextProvider)(text);
      } on Exception {
        // The share sheet is the platform's; nothing to show here.
      }
    } finally {
      if (mounted) setState(() => _sharing = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Theme(
      data: falTheme(Theme.of(context)),
      child: Scaffold(
        appBar: AppBar(title: Text(l10n.falIrajTileLabel)),
        body: SafeArea(child: _body(context)),
      ),
    );
  }

  Widget _body(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final poem = _poem;
    final error = _error;
    final frame = ref.watch(falFrameProvider).value;
    return SingleChildScrollView(
      padding: EdgeInsets.all(tokens.pageMargin),
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 560),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const FalAuthorSelector(current: FalAuthor.iraj),
              SizedBox(height: tokens.spaceMd),
              if (error != null) ...[
                SizedBox(height: tokens.spaceLg),
                Text(
                  _errorText(l10n, error),
                  key: const Key('iraj-error'),
                  textAlign: TextAlign.center,
                  style: AppTypography.bodyMd,
                ),
                if (error.code != GamesErrors.levelNotAllowed &&
                    error.code != GamesErrors.falUnavailable)
                  Center(
                    child: TextButton(
                      key: const Key('iraj-retry'),
                      onPressed: () => _load(),
                      child: Text(l10n.retryButton),
                    ),
                  ),
              ] else if (poem == null)
                const Padding(
                  padding: EdgeInsets.all(32),
                  child: Center(child: CircularProgressIndicator()),
                )
              else ...[
                _page(poem, frame),
                ..._meaning(context, poem),
              ],
              if (poem != null) ...[
                SizedBox(height: tokens.spaceLg),
                Wrap(
                  alignment: WrapAlignment.center,
                  spacing: tokens.spaceSm,
                  runSpacing: tokens.spaceSm,
                  children: [
                    FilledButton.icon(
                      key: const Key('fal-new'),
                      onPressed: _loading || _sharing ? null : _load,
                      icon: const Icon(Icons.refresh),
                      label: Text(l10n.falNewButton),
                    ),
                    OutlinedButton.icon(
                      key: const Key('fal-share'),
                      onPressed: _loading || _sharing ? null : () => _share(poem),
                      icon: const Icon(AppIcons.share),
                      label: Text(l10n.falShareButton),
                    ),
                  ],
                ),
              ],
              SizedBox(height: tokens.spaceMd),
              Text(
                l10n.falIrajDisclaimer,
                key: const Key('iraj-disclaimer'),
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

  Widget _page(IrajPoem poem, ui.Image? frame) {
    return FalFrame(
      key: const Key('iraj-page'),
      image: frame,
      minAspect: 1.1,
      sidePadding: falPoemSidePadding,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (poem.title.isNotEmpty)
            Text(
              poem.title,
              key: const Key('iraj-title'),
              textAlign: TextAlign.center,
              style: AppTypography.labelLg.copyWith(color: falGold),
            ),
          const SizedBox(height: 8),
          IrajVerses(blocks: poem.blocks, fontSize: 16),
        ],
      ),
    );
  }

  /// «معنی شعر»: Ganjoor's reading with its caption and link, when there is
  /// one.
  List<Widget> _meaning(BuildContext context, IrajPoem poem) {
    final summary = poem.summary;
    if (summary == null) return const [];
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final scheme = Theme.of(context).colorScheme;
    final url = poem.sourceUrl;
    return [
      SizedBox(height: tokens.spaceMd),
      FalSection(
        title: l10n.falIrajMeaningTitle,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              summary,
              key: const Key('iraj-summary'),
              textAlign: TextAlign.center,
              style: AppTypography.bodyMd.copyWith(height: 1.8),
            ),
            SizedBox(height: tokens.spaceSm),
            Text(
              l10n.falSummaryByAi,
              key: const Key('iraj-summary-by'),
              textAlign: TextAlign.center,
              style: AppTypography.bodySm.copyWith(
                color: scheme.onSurfaceVariant,
              ),
            ),
            if (url != null && url.startsWith('/'))
              Center(
                child: TextButton(
                  key: const Key('iraj-source-link'),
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
    ];
  }
}
