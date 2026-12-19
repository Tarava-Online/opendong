import 'dart:async';

import 'package:flutter/material.dart';

import '../../games/game_models.dart';
import '../../games/room_controller.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import 'game_pieces.dart';
import 'game_style.dart';
import 'game_widgets.dart';
import 'games_text.dart';

/// All phases of esm-famil (contract section 4.3).
class EsmFamilScreen extends StatefulWidget {
  const EsmFamilScreen({
    required this.room,
    required this.controller,
    this.draftDelay = const Duration(milliseconds: 800),
    super.key,
  });

  final Room room;
  final RoomController controller;

  /// How long typing must pause before a draft is saved.
  final Duration draftDelay;

  @override
  State<EsmFamilScreen> createState() => _EsmFamilScreenState();
}

class _EsmFamilScreenState extends State<EsmFamilScreen> {
  /// One text field per (player, column), made once per round.
  final Map<String, TextEditingController> _fields = {};
  int? _round;
  final Set<String> _dirty = {};
  Timer? _draftTimer;

  /// The cells this phone rejected, as `player/column`.
  final Set<String> _rejects = {};

  String _key(String player, String column) => '$player/$column';

  EsmFamilView? get _view {
    final view = widget.room.view;
    return view is EsmFamilView ? view : null;
  }

  @override
  void dispose() {
    _draftTimer?.cancel();
    for (final c in _fields.values) {
      c.dispose();
    }
    super.dispose();
  }

  /// A new round starts with empty fields and no rejections.
  void _syncRound(EsmFamilView view) {
    if (_round == view.round) return;
    _round = view.round;
    // The old fields are still on screen in this frame: dispose after it.
    final old = _fields.values.toList();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      for (final c in old) {
        c.dispose();
      }
    });
    _fields.clear();
    _dirty.clear();
    _rejects.clear();
    _draftTimer?.cancel();
  }

  TextEditingController _field(EsmFamilView view, String player, String col) {
    return _fields.putIfAbsent(
      _key(player, col),
      () => TextEditingController(text: view.myAnswers[player]?[col] ?? ''),
    );
  }

  Map<String, Object?> _answers(EsmFamilView view, String player) => {
    for (final col in view.columns) col: _field(view, player, col).text.trim(),
  };

  void _changed(String player) {
    _dirty.add(player);
    _draftTimer?.cancel();
    _draftTimer = Timer(widget.draftDelay, _saveDrafts);
  }

  Future<void> _saveDrafts() async {
    final view = _view;
    if (view == null || view.phase != EsmFamilView.write) return;
    final players = _dirty.toList();
    _dirty.clear();
    for (final player in players) {
      if (view.submitted.contains(player)) continue;
      await widget.controller.act(
        player,
        'save',
        data: {'answers': _answers(view, player)},
        quiet: true,
      );
    }
  }

  Future<void> _submit(EsmFamilView view, String player) async {
    _draftTimer?.cancel();
    _dirty.remove(player);
    await sendAction(
      context,
      widget.controller,
      player,
      'submit',
      data: {'answers': _answers(view, player)},
    );
  }

  @override
  Widget build(BuildContext context) {
    final view = _view;
    if (view == null) return const GamePage(children: [WaitingCard()]);
    _syncRound(view);
    return switch (view.phase) {
      EsmFamilView.write => _write(context, view),
      EsmFamilView.check => _check(context, view),
      _ => const GamePage(children: [WaitingCard()]),
    };
  }

  /// One ruled line of the notebook: the column, the input, a gold tick once
  /// something is written.
  Widget _ruledRow(
    AppLocalizations l10n,
    EsmFamilView view,
    RoomPlayer player,
    String col,
    GameTone tone, {
    required bool last,
  }) {
    final scheme = Theme.of(context).colorScheme;
    final controller = _field(view, player.id, col);
    final filled = controller.text.trim().isNotEmpty;
    return Container(
      key: Key('ef-row-line-${player.id}-$col'),
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
      decoration: BoxDecoration(
        border: last
            ? null
            : Border(bottom: BorderSide(color: scheme.outlineVariant)),
      ),
      child: Row(
        children: [
          SizedBox(
            width: 76,
            child: Text(
              columnName(l10n, col),
              style: AppTypography.titleMd.copyWith(color: scheme.onSurface),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: TextField(
              key: Key('ef-field-${player.id}-$col'),
              controller: controller,
              maxLength: 40,
              textInputAction: TextInputAction.next,
              onChanged: (_) {
                setState(() {});
                _changed(player.id);
              },
              style: AppTypography.bodyMd.copyWith(
                color: scheme.onSurface,
                fontSize: 16,
              ),
              decoration: InputDecoration(
                hintText: l10n.gamesEfHint(view.letter),
                hintStyle: AppTypography.bodyMd.copyWith(
                  color: scheme.onSurfaceVariant,
                ),
                counterText: '',
                filled: false,
                border: UnderlineInputBorder(
                  borderSide: BorderSide(color: scheme.outlineVariant),
                ),
                enabledBorder: UnderlineInputBorder(
                  borderSide: BorderSide(color: scheme.outlineVariant),
                ),
                focusedBorder: UnderlineInputBorder(
                  borderSide: BorderSide(color: tone.second, width: 2),
                ),
              ),
            ),
          ),
          const SizedBox(width: 8),
          SizedBox(
            width: 28,
            child: filled
                ? Icon(
                    Icons.check_circle_outline,
                    key: Key('ef-tick-${player.id}-$col'),
                    color: tone.accent,
                    size: 26,
                  )
                : null,
          ),
        ],
      ),
    );
  }

  Widget _write(BuildContext context, EsmFamilView view) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final tone = GamePalette.at(context, GameIds.esmFamil);
    final room = widget.room;
    final deadline = room.deadline;
    final line = roundLine(l10n, room);
    return GamePage(
      children: [
        Row(
          children: [
            Container(
              width: 88,
              height: 88,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: cardColor(scheme),
                borderRadius: BorderRadius.circular(22),
                border: Border.all(color: tone.accent, width: 3),
                boxShadow: softShadow,
              ),
              child: Text(
                view.letter,
                key: const Key('ef-letter'),
                style: AppTypography.displayLg.copyWith(
                  fontSize: 52,
                  height: 1.2,
                  color: tone.ink,
                ),
              ),
            ),
            SizedBox(width: tokens.spaceMd),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    l10n.gamesEfLetter,
                    style: AppTypography.bodySm.copyWith(
                      color: scheme.onSurfaceVariant,
                    ),
                  ),
                  if (line != null)
                    Text(
                      line,
                      key: const Key('ef-round'),
                      style: AppTypography.titleMd,
                    ),
                ],
              ),
            ),
            if (deadline != null)
              PaletteRing(
                controller: widget.controller,
                deadline: deadline,
                tone: tone,
                color: tone.second,
                totalMs: roomTotalMs(room),
                size: 84,
                fontSize: 20,
              ),
          ],
        ),
        for (final player in room.mine) ...[
          SizedBox(height: tokens.spaceLg),
          if (room.mine.length > 1)
            Padding(
              padding: EdgeInsets.only(bottom: tokens.spaceSm),
              child: Text(
                l10n.gamesEfFor(player.name),
                style: AppTypography.titleMd,
              ),
            ),
          if (view.submitted.contains(player.id))
            Padding(
              padding: EdgeInsets.all(tokens.spaceMd),
              child: Text(
                l10n.gamesEfSent,
                key: Key('ef-sent-${player.id}'),
                textAlign: TextAlign.center,
                style: AppTypography.bodyMd.copyWith(color: tone.second),
              ),
            )
          else ...[
            Container(
              key: Key('ef-notebook-${player.id}'),
              decoration: BoxDecoration(
                color: cardColor(scheme),
                borderRadius: BorderRadius.circular(24),
                border: Border.all(color: scheme.outlineVariant),
                boxShadow: softShadow,
              ),
              child: Column(
                children: [
                  for (final (i, col) in view.columns.indexed)
                    _ruledRow(
                      l10n,
                      view,
                      player,
                      col,
                      tone,
                      last: i == view.columns.length - 1,
                    ),
                ],
              ),
            ),
            SizedBox(height: tokens.spaceLg),
            PillButton(
              buttonKey: Key('ef-submit-${player.id}'),
              tone: tone,
              icon: Icons.back_hand_outlined,
              label: l10n.gamesEfSubmit,
              onPressed: () => _submit(view, player.id),
            ),
            SizedBox(height: tokens.spaceSm),
            Text(
              l10n.gamesEfSubmitHint,
              textAlign: TextAlign.center,
              style: AppTypography.bodySm.copyWith(
                color: scheme.onSurfaceVariant,
              ),
            ),
          ],
        ],
      ],
    );
  }

  Future<void> _toggleReject(
    EsmFamilView view,
    String owner,
    String column,
  ) async {
    final me = firstMine(widget.room, (_) => true);
    if (me == null) return;
    final key = _key(owner, column);
    final on = !_rejects.contains(key);
    final ok = await sendAction(
      context,
      widget.controller,
      me.id,
      'reject',
      data: {'player_id': owner, 'column': column, 'on': on},
    );
    if (!ok || !mounted) return;
    setState(() => on ? _rejects.add(key) : _rejects.remove(key));
  }

  Widget _check(BuildContext context, EsmFamilView view) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final room = widget.room;
    final sheet = view.sheet ?? const <SheetRow>[];
    final host = room.player(room.hostId);
    final me = firstMine(room, (_) => true);
    const nameWidth = 110.0;
    const cellWidth = 120.0;
    final tone = GamePalette.at(context, GameIds.esmFamil);
    return GamePage(
      children: [
        Text(
          l10n.gamesEfCheckTitle,
          textAlign: TextAlign.center,
          style: AppTypography.headlineMd,
        ),
        Text(
          l10n.gamesEfCheckHint,
          textAlign: TextAlign.center,
          style: AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant),
        ),
        SizedBox(height: tokens.spaceMd),
        // The sheet scrolls sideways inside the page, which scrolls down.
        SingleChildScrollView(
          key: const Key('ef-sheet-scroll'),
          scrollDirection: Axis.horizontal,
          child: Table(
            key: const Key('ef-sheet'),
            defaultColumnWidth: const FixedColumnWidth(cellWidth),
            columnWidths: const {0: FixedColumnWidth(nameWidth)},
            border: TableBorder.all(color: scheme.outlineVariant),
            defaultVerticalAlignment: TableCellVerticalAlignment.middle,
            children: [
              TableRow(
                decoration: BoxDecoration(color: scheme.surfaceContainer),
                children: [
                  _head(l10n.gamesEfPlayerColumn),
                  for (final col in view.columns) _head(columnName(l10n, col)),
                ],
              ),
              for (final row in sheet)
                TableRow(
                  children: [
                    _head(
                      room.player(row.playerId)?.name ?? '',
                      key: Key('ef-row-${row.playerId}'),
                    ),
                    for (final col in view.columns)
                      _cell(view, row, col),
                  ],
                ),
            ],
          ),
        ),
        SizedBox(height: tokens.spaceLg),
        if (room.isHost && me != null)
          PillButton(
            buttonKey: const Key('ef-confirm'),
            tone: tone,
            label: l10n.gamesEfConfirm,
            onPressed: () =>
                sendAction(context, widget.controller, me.id, 'confirm'),
          )
        else
          Text(
            l10n.gamesEfWaitConfirm(host?.name ?? ''),
            key: const Key('ef-wait-confirm'),
            textAlign: TextAlign.center,
            style: AppTypography.bodyMd.copyWith(
              color: scheme.onSurfaceVariant,
            ),
          ),
      ],
    );
  }

  Widget _head(String text, {Key? key}) => Padding(
    padding: const EdgeInsets.all(8),
    child: Text(
      text,
      key: key,
      textAlign: TextAlign.center,
      style: AppTypography.labelLg,
    ),
  );

  Widget _cell(EsmFamilView view, SheetRow row, String col) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final cell = row.answers[col];
    final text = cell?.text ?? '';
    final mineRejected = _rejects.contains(_key(row.playerId, col));
    final rejected = (cell?.rejected ?? false) || mineRejected;
    final style = AppTypography.bodyMd.copyWith(
      decoration: rejected ? TextDecoration.lineThrough : null,
      color: rejected ? scheme.error : scheme.onSurface,
    );
    return InkWell(
      key: Key('ef-cell-${row.playerId}-$col'),
      onTap: text.isEmpty ? null : () => _toggleReject(view, row.playerId, col),
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 56),
        child: Padding(
          padding: const EdgeInsets.all(8),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(text, textAlign: TextAlign.center, style: style),
              if (cell != null && text.isNotEmpty)
                Text(
                  rejected
                      ? l10n.gamesEfRejected
                      : l10n.gamesPoints(cell.points),
                  style: AppTypography.bodySm.copyWith(
                    color: rejected
                        ? scheme.error
                        : scheme.onSurfaceVariant,
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}
