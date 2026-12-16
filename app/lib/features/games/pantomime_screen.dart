import 'package:flutter/material.dart';

import '../../games/game_models.dart';
import '../../games/room_controller.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'game_widgets.dart';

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
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final gap = SizedBox(height: tokens.spaceMd);
    return GamePage(
      children: [
        Text(
          l10n.gamesRoundOf(view.round, view.rounds),
          textAlign: TextAlign.center,
          style: AppTypography.labelLg,
        ),
        SizedBox(height: tokens.spaceSm),
        TeamScores(scores: view.teamScores, active: view.team),
        gap,
        ..._phase(context, view),
      ],
    );
  }

  List<Widget> _phase(BuildContext context, PantomimeView view) =>
      switch (view.phase) {
        PantomimeView.ready => _ready(context, view),
        PantomimeView.acting => _acting(context, view),
        PantomimeView.result => _result(context, view),
        PantomimeView.voting => _vote(context, view),
        _ => const [WaitingCard()],
      };

  String _actorName(PantomimeView view) =>
      room.player(view.actorId)?.name ?? '';

  List<Widget> _ready(BuildContext context, PantomimeView view) {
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
      BigPanel(
        child: Text(
          mine ? l10n.gamesPtHandTo(name) : l10n.gamesPtWaitFor(name),
          key: const Key('pt-ready-text'),
          textAlign: TextAlign.center,
          style: AppTypography.headlineMd,
        ),
      ),
      if (mine && actor != null)
        if (view.choices.isEmpty)
          BigButton(
            key: const Key('pt-begin'),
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

  List<Widget> _acting(BuildContext context, PantomimeView view) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final actor = view.actorId;
    final secret = view.secret;
    final judge = firstMine(
      room,
      (p) => p.team != null && p.team != view.team && p.id != actor,
    );
    return [
      Countdown(controller: controller, deadline: room.deadline),
      SizedBox(height: tokens.spaceMd),
      if (view.points != null)
        Text(
          [
            ?view.category,
            l10n.gamesPoints(view.points!),
          ].join(' · '),
          key: const Key('pt-worth'),
          textAlign: TextAlign.center,
          style: AppTypography.titleMd,
        ),
      if (room.controls(actor) && actor != null) ...[
        if (secret != null)
          HoldToReveal(
            text: secret.text,
            hint: l10n.gamesPtHold,
            cover: l10n.gamesPtSecretCover,
          )
        else
          const WaitingCard(),
        BigButton(
          key: const Key('pt-skip'),
          label: l10n.gamesPtSkip,
          kind: BigButtonKind.outlined,
          onPressed: () => sendAction(context, controller, actor, 'skip'),
        ),
      ] else ...[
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
      // Also on the phone of the actor when it plays for the other team too
      // (guests on one phone): nobody else could end the turn.
      if (judge != null) ...[
        SizedBox(height: tokens.spaceMd),
        Text(
          l10n.gamesPtJudgeTitle,
          textAlign: TextAlign.center,
          style: AppTypography.labelLg,
        ),
        BigButton(
          key: const Key('pt-correct'),
          label: l10n.gamesPtCorrect,
          onPressed: () =>
              sendAction(context, controller, judge.id, 'correct'),
        ),
        BigButton(
          key: const Key('pt-foul'),
          label: l10n.gamesPtFoul,
          kind: BigButtonKind.tonal,
          onPressed: () => sendAction(context, controller, judge.id, 'foul'),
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
    return BigPanel(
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

  List<Widget> _result(BuildContext context, PantomimeView view) {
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
      Countdown(controller: controller, deadline: room.deadline, size: 40),
      _lastCard(context, view),
      if (view.objection)
        Text(
          l10n.gamesPtObjectionOpen,
          key: const Key('pt-objection-open'),
          textAlign: TextAlign.center,
          style: AppTypography.bodyMd.copyWith(color: scheme.primary),
        ),
      if (canObject) ...[
        BigButton(
          key: const Key('pt-object'),
          label: l10n.gamesPtObject,
          kind: BigButtonKind.outlined,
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

  List<Widget> _vote(BuildContext context, PantomimeView view) {
    final l10n = AppLocalizations.of(context);
    return [
      Countdown(controller: controller, deadline: room.deadline, size: 40),
      _lastCard(context, view),
      VotePanel(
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

  String _levelName(AppLocalizations l10n, String level) => switch (level) {
    'easy' => l10n.gamesPtEasy,
    'medium' => l10n.gamesPtMedium,
    _ => l10n.gamesPtHard,
  };

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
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
                  onPressed: () => setState(() => _category = c.category),
                ),
            ],
          ),
          SizedBox(height: tokens.spaceSm),
          BigButton(
            key: const Key('pt-random'),
            label: l10n.gamesPtRandom,
            kind: BigButtonKind.outlined,
            onPressed: () => widget.onBegin(const {}),
          ),
        ] else ...[
          Text(
            l10n.gamesPtPickLevel(picked.category),
            key: const Key('pt-picked'),
            textAlign: TextAlign.center,
            style: AppTypography.titleMd,
          ),
          // The clock starts with this button.
          for (final level in picked.levels)
            BigButton(
              key: Key('pt-level-$level'),
              label: l10n.gamesPtLevelWorth(
                _levelName(l10n, level),
                PantomimeChoice.levelPoints[level]!,
              ),
              onPressed: () => widget.onBegin({
                'category': picked.category,
                'level': level,
              }),
            ),
          BigButton(
            key: const Key('pt-other-category'),
            label: l10n.gamesPtOtherCategory,
            kind: BigButtonKind.outlined,
            onPressed: () => setState(() => _category = null),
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
    super.key,
  });

  final String text;

  /// Shown on the cover.
  final String hint;

  /// The screen reader text of the cover.
  final String cover;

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
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Listener(
      onPointerDown: (_) => _set(true),
      onPointerUp: (_) => _set(false),
      onPointerCancel: (_) => _set(false),
      child: Semantics(
        label: _held ? null : widget.cover,
        child: Container(
          key: const Key('secret-card'),
          constraints: const BoxConstraints(minHeight: 200),
          alignment: Alignment.center,
          padding: EdgeInsets.all(tokens.spaceLg),
          margin: EdgeInsets.symmetric(vertical: tokens.spaceSm),
          decoration: BoxDecoration(
            color: _held ? scheme.tertiaryContainer : scheme.primaryContainer,
            borderRadius: BorderRadius.circular(tokens.radiusXl),
          ),
          child: _held
              ? Text(
                  widget.text,
                  key: const Key('secret-text'),
                  textAlign: TextAlign.center,
                  style: AppTypography.displayLgMobile.copyWith(
                    color: scheme.onTertiaryContainer,
                  ),
                )
              : Text(
                  widget.hint,
                  key: const Key('secret-hint'),
                  textAlign: TextAlign.center,
                  style: AppTypography.titleMd.copyWith(
                    color: scheme.onPrimaryContainer,
                  ),
                ),
        ),
      ),
    );
  }
}
