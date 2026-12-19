import 'package:flutter/material.dart';

import '../../games/game_models.dart';
import '../../games/room_controller.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'game_pieces.dart';
import 'game_style.dart';
import 'game_widgets.dart';

String _levelName(AppLocalizations l10n, String level) => switch (level) {
  'easy' => l10n.gamesPtEasy,
  'medium' => l10n.gamesPtMedium,
  _ => l10n.gamesPtHard,
};

/// «سخت · ۳۰ امتیاز»: the level is told by the points of the word.
String _worthText(AppLocalizations l10n, int points) {
  final level = PantomimeChoice.levelPoints.entries
      .where((e) => e.value == points)
      .map((e) => e.key)
      .firstOrNull;
  final text = l10n.gamesPoints(points);
  return level == null ? text : '${_levelName(l10n, level)} · $text';
}

/// A white rounded card with a soft shadow.
class _Card extends StatelessWidget {
  const _Card({required this.child, this.minHeight = 0, this.cardKey});

  final Widget child;
  final double minHeight;
  final Key? cardKey;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Container(
      key: cardKey,
      constraints: BoxConstraints(minHeight: minHeight),
      padding: EdgeInsets.all(tokens.spaceLg),
      margin: EdgeInsets.symmetric(vertical: tokens.spaceSm),
      decoration: BoxDecoration(
        color: cardColor(scheme),
        borderRadius: BorderRadius.circular(32),
        boxShadow: softShadow,
      ),
      child: child,
    );
  }
}

/// The category chip and the difficulty / points chip of the card in play.
class _CardChips extends StatelessWidget {
  const _CardChips({required this.category, required this.points});

  final String? category;
  final int? points;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tone = GamePalette.at(context, GameIds.pantomime);
    return Wrap(
      alignment: WrapAlignment.spaceBetween,
      spacing: 8,
      runSpacing: 8,
      children: [
        if (category != null)
          InfoChip(
            textKey: const Key('pt-category'),
            text: category!,
            background: scheme.surfaceContainerHigh,
            foreground: scheme.onSurface,
          ),
        if (points != null)
          InfoChip(
            textKey: const Key('pt-worth'),
            text: _worthText(l10n, points!),
            background: tone.accentSoft,
            foreground: tone.onAccentSoft,
          ),
      ],
    );
  }
}

/// All phases of pantomime (contract section 4.1).
class PantomimeScreen extends StatelessWidget {
  const PantomimeScreen({
    required this.room,
    required this.controller,
    super.key,
  });

  final Room room;
  final RoomController controller;

  @override
  Widget build(BuildContext context) {
    final view = room.view;
    if (view is! PantomimeView) return const GamePage(children: [WaitingCard()]);
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tone = GamePalette.at(context, GameIds.pantomime);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final deadline = room.deadline;
    final big = view.phase == PantomimeView.acting;
    final line = roundLine(l10n, room);
    return GamePage(
      children: [
        if (deadline != null &&
            (big ||
                view.phase == PantomimeView.result ||
                view.phase == PantomimeView.voting)) ...[
          Center(
            child: PaletteRing(
              controller: controller,
              deadline: deadline,
              tone: tone,
              totalMs: big ? roomTotalMs(room) : null,
              size: big ? 168 : 96,
              fontSize: big ? 44 : 26,
            ),
          ),
          SizedBox(height: tokens.spaceMd),
        ],
        TeamChips(scores: view.teamScores, active: view.team, tone: tone),
        if (line != null)
          Padding(
            padding: EdgeInsets.only(top: tokens.spaceSm),
            child: Text(
              line,
              key: const Key('pt-round'),
              textAlign: TextAlign.center,
              style: AppTypography.bodyMd.copyWith(
                color: scheme.onSurfaceVariant,
              ),
            ),
          ),
        SizedBox(height: tokens.spaceMd),
        ..._phase(context, view, tone),
      ],
    );
  }

  List<Widget> _phase(BuildContext context, PantomimeView view, GameTone tone) =>
      switch (view.phase) {
        PantomimeView.ready => _ready(context, view, tone),
        PantomimeView.acting => _acting(context, view, tone),
        PantomimeView.result => _result(context, view, tone),
        PantomimeView.voting => _vote(context, view, tone),
        _ => const [WaitingCard()],
      };

  String _actorName(PantomimeView view) =>
      room.player(view.actorId)?.name ?? '';

  List<Widget> _ready(BuildContext context, PantomimeView view, GameTone tone) {
    final l10n = AppLocalizations.of(context);
    final actor = view.actorId;
    final name = _actorName(view);
    final mine = room.controls(actor);
    return [
      if (view.team != null)
        Text(
          l10n.gamesPtTurn(view.team! + 1),
          textAlign: TextAlign.center,
          style: AppTypography.titleMd,
        ),
      _Card(
        child: Text(
          mine ? l10n.gamesPtHandTo(name) : l10n.gamesPtWaitFor(name),
          key: const Key('pt-ready-text'),
          textAlign: TextAlign.center,
          style: AppTypography.headlineMd,
        ),
      ),
      if (mine && actor != null)
        if (view.choices.isEmpty)
          PillButton(
            buttonKey: const Key('pt-begin'),
            tone: tone,
            label: l10n.gamesPtBegin,
            onPressed: () => sendAction(context, controller, actor, 'begin'),
          )
        else
          WordPicker(
            // A new turn starts without a pick.
            key: ValueKey('pick-${view.round}-$actor'),
            choices: view.choices,
            onBegin: (data) =>
                sendAction(context, controller, actor, 'begin', data: data),
          ),
    ];
  }

  List<Widget> _acting(BuildContext context, PantomimeView view, GameTone tone) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final actor = view.actorId;
    final secret = view.secret;
    final judge = firstMine(
      room,
      (p) => p.team != null && p.team != view.team && p.id != actor,
    );
    final chips = _CardChips(category: view.category, points: view.points);
    final hasChips = view.category != null || view.points != null;
    return [
      if (room.controls(actor) && actor != null) ...[
        if (secret != null)
          HoldToReveal(
            text: secret.text,
            hint: l10n.gamesPtHold,
            cover: l10n.gamesPtSecretCover,
            caption: l10n.gamesPtOnlyActor,
            header: hasChips ? chips : null,
          )
        else
          const WaitingCard(),
        SizedBox(height: tokens.spaceSm),
        PillButton(
          buttonKey: const Key('pt-skip'),
          tone: tone,
          kind: PillKind.tonal,
          label: l10n.gamesPtSkip,
          onPressed: () => sendAction(context, controller, actor, 'skip'),
        ),
      ] else ...[
        _Card(
          child: Column(
            children: [
              if (hasChips) chips,
              SizedBox(height: tokens.spaceMd),
              Text(
                l10n.gamesPtActorWatch(_actorName(view)),
                textAlign: TextAlign.center,
                style: AppTypography.headlineMd,
              ),
              if (judge == null)
                Padding(
                  padding: EdgeInsets.only(top: tokens.spaceMd),
                  child: Text(
                    l10n.gamesPtGuess,
                    key: const Key('pt-guess'),
                    textAlign: TextAlign.center,
                    style: AppTypography.titleMd,
                  ),
                ),
            ],
          ),
        ),
      ],
      // Also on the phone of the actor when it plays for the other team too
      // (guests on one phone): nobody else could end the turn.
      if (judge != null) ...[
        SizedBox(height: tokens.spaceMd),
        Text(
          l10n.gamesPtJudgeTitle,
          textAlign: TextAlign.center,
          style: AppTypography.labelLg,
        ),
        SizedBox(height: tokens.spaceSm),
        PillRow(
          children: [
            PillButton(
              buttonKey: const Key('pt-correct'),
              tone: tone,
              label: l10n.gamesPtCorrect,
              onPressed: () =>
                  sendAction(context, controller, judge.id, 'correct'),
            ),
            PillButton(
              buttonKey: const Key('pt-foul'),
              tone: tone,
              kind: PillKind.tonal,
              label: l10n.gamesPtFoul,
              onPressed: () =>
                  sendAction(context, controller, judge.id, 'foul'),
            ),
          ],
        ),
      ],
    ];
  }

  /// The team that lost the point of [last], or null when none may object.
  int? _losingTeam(PantomimeLast last) {
    final team = last.team;
    if (team != 0 && team != 1) return null;
    return switch (last.outcome) {
      'correct' => 1 - team!,
      'foul' => team,
      _ => null,
    };
  }

  String _outcomeText(AppLocalizations l10n, PantomimeLast last) =>
      switch (last.outcome) {
        'correct' => l10n.gamesPtOutcomeCorrect(last.points),
        'foul' => l10n.gamesPtOutcomeFoul,
        'timeout' => l10n.gamesPtOutcomeTimeout,
        'cancelled' => l10n.gamesPtOutcomeCancelled,
        _ => '',
      };

  Widget _lastCard(BuildContext context, PantomimeView view) {
    final l10n = AppLocalizations.of(context);
    final last = view.last;
    final word = last?.word ?? view.word;
    return _Card(
      child: Column(
        children: [
          if (last != null)
            Text(
              _outcomeText(l10n, last),
              key: const Key('pt-outcome'),
              textAlign: TextAlign.center,
              style: AppTypography.headlineMd,
            ),
          if (word != null)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                l10n.gamesPtWordWas(word),
                key: const Key('pt-word'),
                textAlign: TextAlign.center,
                style: AppTypography.titleMd,
              ),
            ),
        ],
      ),
    );
  }

  List<Widget> _result(BuildContext context, PantomimeView view, GameTone tone) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final last = view.last;
    final losing = last == null ? null : _losingTeam(last);
    final objector = losing == null
        ? null
        : firstMine(room, (p) => p.team == losing);
    final canObject =
        objector != null &&
        losing != null &&
        !view.objection &&
        view.objectionsLeft[losing] > 0;
    return [
      _lastCard(context, view),
      if (view.objection)
        Text(
          l10n.gamesPtObjectionOpen,
          key: const Key('pt-objection-open'),
          textAlign: TextAlign.center,
          style: AppTypography.bodyMd.copyWith(color: tone.ink),
        ),
      if (canObject) ...[
        PillButton(
          buttonKey: const Key('pt-object'),
          tone: tone,
          kind: PillKind.tonal,
          label: l10n.gamesPtObject,
          onPressed: () =>
              sendAction(context, controller, objector.id, 'object'),
        ),
        Text(
          l10n.gamesPtObjectionsLeft(view.objectionsLeft[losing]),
          textAlign: TextAlign.center,
          style: AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant),
        ),
      ],
    ];
  }

  List<Widget> _vote(BuildContext context, PantomimeView view, GameTone tone) {
    final l10n = AppLocalizations.of(context);
    return [
      _lastCard(context, view),
      VotePanel(
        tone: tone,
        question: l10n.gamesPtVoteQuestion,
        room: room,
        vote: view.vote,
        eligible: (p) => p.id != view.actorId,
        onVote: (playerId, agree) => sendAction(
          context,
          controller,
          playerId,
          'vote',
          data: {'agree': agree},
        ),
      ),
    ];
  }
}

/// The actor picks a category and a level, or takes a random word.
class WordPicker extends StatefulWidget {
  const WordPicker({required this.choices, required this.onBegin, super.key});

  final List<PantomimeChoice> choices;

  /// The data of the `begin` action: empty for a random word.
  final void Function(Map<String, Object?> data) onBegin;

  @override
  State<WordPicker> createState() => _WordPickerState();
}

class _WordPickerState extends State<WordPicker> {
  String? _category;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final tone = GamePalette.at(context, GameIds.pantomime);
    final picked = widget.choices
        .where((c) => c.category == _category)
        .firstOrNull;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (picked == null) ...[
          Text(
            l10n.gamesPtPickCategory,
            textAlign: TextAlign.center,
            style: AppTypography.titleMd,
          ),
          SizedBox(height: tokens.spaceSm),
          Wrap(
            alignment: WrapAlignment.center,
            spacing: tokens.spaceSm,
            runSpacing: tokens.spaceSm,
            children: [
              for (final (i, c) in widget.choices.indexed)
                ActionChip(
                  key: Key('pt-category-$i'),
                  label: Text(c.category),
                  shape: const StadiumBorder(),
                  onPressed: () => setState(() => _category = c.category),
                ),
            ],
          ),
          SizedBox(height: tokens.spaceMd),
          PillButton(
            buttonKey: const Key('pt-random'),
            tone: tone,
            kind: PillKind.tonal,
            label: l10n.gamesPtRandom,
            onPressed: () => widget.onBegin(const {}),
          ),
        ] else ...[
          Text(
            l10n.gamesPtPickLevel(picked.category),
            key: const Key('pt-picked'),
            textAlign: TextAlign.center,
            style: AppTypography.titleMd,
          ),
          SizedBox(height: tokens.spaceSm),
          // The clock starts with this button.
          for (final level in picked.levels)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: PillButton(
                buttonKey: Key('pt-level-$level'),
                tone: tone,
                label: l10n.gamesPtLevelWorth(
                  _levelName(l10n, level),
                  PantomimeChoice.levelPoints[level]!,
                ),
                onPressed: () => widget.onBegin({
                  'category': picked.category,
                  'level': level,
                }),
              ),
            ),
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 4),
            child: PillButton(
              buttonKey: const Key('pt-other-category'),
              tone: tone,
              kind: PillKind.tonal,
              label: l10n.gamesPtOtherCategory,
              onPressed: () => setState(() => _category = null),
            ),
          ),
        ],
      ],
    );
  }
}

/// The secret card: its text is only built while a finger is held on it.
/// Nothing of the word is in the widget tree before that.
class HoldToReveal extends StatefulWidget {
  const HoldToReveal({
    required this.text,
    required this.hint,
    required this.cover,
    this.caption,
    this.header,
    super.key,
  });

  final String text;

  /// Shown on the cover.
  final String hint;

  /// The screen reader text of the cover.
  final String cover;

  /// A small line at the foot of the card.
  final String? caption;

  /// The chips at the top of the card.
  final Widget? header;

  @override
  State<HoldToReveal> createState() => _HoldToRevealState();
}

class _HoldToRevealState extends State<HoldToReveal> {
  bool _held = false;

  void _set(bool held) {
    if (_held != held) setState(() => _held = held);
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tone = GamePalette.at(context, GameIds.pantomime);
    return Listener(
      onPointerDown: (_) => _set(true),
      onPointerUp: (_) => _set(false),
      onPointerCancel: (_) => _set(false),
      child: Semantics(
        label: _held ? null : widget.cover,
        child: _Card(
          cardKey: const Key('secret-card'),
          minHeight: 280,
          child: Column(
            children: [
              ?widget.header,
              const SizedBox(height: 24),
              if (_held)
                Text(
                  widget.text,
                  key: const Key('secret-text'),
                  textAlign: TextAlign.center,
                  style: AppTypography.displayLgMobile.copyWith(
                    color: tone.ink,
                  ),
                )
              else
                Text(
                  widget.hint,
                  key: const Key('secret-hint'),
                  textAlign: TextAlign.center,
                  style: AppTypography.titleMd.copyWith(
                    color: scheme.onSurfaceVariant,
                  ),
                ),
              if (widget.caption != null) ...[
                const SizedBox(height: 24),
                Text(
                  widget.caption!,
                  key: const Key('pt-only-actor'),
                  textAlign: TextAlign.center,
                  style: AppTypography.bodySm.copyWith(
                    color: scheme.onSurfaceVariant,
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}
