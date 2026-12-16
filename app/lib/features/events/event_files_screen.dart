import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../api/api_error.dart';
import '../../billing/billing_providers.dart';
import '../../billing/gift_providers.dart';
import '../../api/file_models.dart';
import '../../core/jalali_format.dart';
import '../../files/downloads.dart';
import '../../files/file_name.dart';
import '../../files/file_platform.dart';
import '../../files/files_providers.dart';
import '../../files/gallery_seen.dart';
import '../../files/upload_queue.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../push/push_message.dart';
import '../../push/push_platform.dart';
import '../../router/app_router.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../profile/platform_services.dart';
import '../profile/profile_widgets.dart';
import 'event_format.dart';
import 'photo_viewer.dart';

/// «۱٫۵ مگابایت» / "1.5 MB"; binary units, as the server's limits.
String fileSizeText(AppLocalizations l10n, int bytes) {
  String number(double value) {
    var text = value.toStringAsFixed(1);
    if (text.endsWith('.0')) text = text.substring(0, text.length - 2);
    if (l10n.localeName == 'fa') text = text.replaceAll('.', '٫');
    return localDigits(l10n, text);
  }

  if (bytes < 1024 * 1024) {
    return l10n.sizeKilobytes(localDigits(l10n, '${(bytes / 1024).ceil()}'));
  }
  return l10n.sizeMegabytes(number(bytes / (1024 * 1024)));
}

/// Keeps a name of the other direction from reordering the line around it.
String _isolated(String text) => '\u2068$text\u2069';

/// The shared files of one event (ADR-0009). Lists metadata only: a file is
/// downloaded when it is tapped, never before.
class EventFilesScreen extends ConsumerStatefulWidget {
  const EventFilesScreen({
    required this.groupId,
    required this.eventId,
    this.onOpenPurchase,
    super.key,
  });

  final String groupId;
  final String eventId;

  /// Opens the purchase screen from the "needs the subscription" notice; the
  /// billing route when null. The button only exists where the build can buy.
  final Future<void> Function()? onOpenPurchase;

  @override
  ConsumerState<EventFilesScreen> createState() => _EventFilesScreenState();
}

class _EventFilesScreenState extends ConsumerState<EventFilesScreen>
    with WidgetsBindingObserver {
  /// Null until the first page has arrived.
  List<EventFile>? _files;
  String? _nextCursor;
  ApiException? _error;
  ApiException? _moreError;

  /// The server has no shared files yet.
  bool _unsupported = false;
  bool _canUpload = false;

  /// The server blocks uploads until the media subscription is bought.
  bool _needsSubscription = false;

  /// Uploading works only because of the group's gift: photos only.
  bool _giftOnly = false;
  int _used = 0;
  int _quota = 0;
  bool _loadingMore = false;
  bool _picking = false;

  /// The choice of the add sheet; kept while the screen is open.
  bool _removeLocation = false;
  int _epoch = 0;

  /// Stored while a page was on its way.
  final _arrived = <EventFile>[];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    dismissPushNotification(ref.read(pushPlatformProvider), PushCategory.files);
    _load();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) return;
    dismissPushNotification(ref.read(pushPlatformProvider), PushCategory.files);
    // A saved file may have been deleted in another app meanwhile.
    _check();
  }

  void _check() {
    final files = _files;
    if (!mounted || files == null) return;
    unawaited(
      ref
          .read(downloadsProvider.notifier)
          .check(widget.eventId, files, complete: _nextCursor == null),
    );
  }

  Future<void> _load() async {
    final epoch = ++_epoch;
    _arrived.clear();
    try {
      final page = await ref
          .read(filesApiProvider)
          .list(widget.groupId, widget.eventId);
      if (!mounted || epoch != _epoch) return;
      setState(() {
        _files = page.files;
        _nextCursor = page.nextCursor;
        _canUpload = page.canUpload;
        _needsSubscription = page.uploadNeedsSubscription;
        _giftOnly = page.giftOnly;
        _used = page.usedBytes;
        _quota = page.quotaBytes;
        _error = null;
        _moreError = null;
        _loadingMore = false;
        _unsupported = false;
        _arrived.forEach(_insert);
      });
      _check();
      if (page.files.firstOrNull case final newest?) {
        unawaited(
          ref
              .read(gallerySeenProvider.notifier)
              .markSeen(widget.groupId, widget.eventId, newest.createdAt),
        );
      }
    } on ApiException catch (e) {
      if (!mounted || epoch != _epoch) return;
      setState(() {
        _loadingMore = false;
        // A server without the route answers 404 without the contract's code.
        _unsupported = e.statusCode == 404 && e.code != ApiErrorCode.notFound;
        _error = _unsupported ? null : e;
        if (e.code == ApiErrorCode.notFound) _files = null;
      });
    }
  }

  Future<void> _loadMore() async {
    final cursor = _nextCursor;
    if (cursor == null || _loadingMore) return;
    final epoch = _epoch;
    setState(() {
      _loadingMore = true;
      _moreError = null;
    });
    try {
      final page = await ref
          .read(filesApiProvider)
          .list(widget.groupId, widget.eventId, cursor: cursor);
      if (!mounted || epoch != _epoch) return;
      final known = {for (final f in _files!) f.id};
      final added = [
        for (final f in page.files)
          if (!known.contains(f.id)) f,
      ];
      setState(() {
        _files = [..._files!, ...added];
        // A page that adds nothing ends the list.
        _nextCursor = added.isEmpty || page.nextCursor == cursor
            ? null
            : page.nextCursor;
        _used = page.usedBytes;
        _loadingMore = false;
      });
      _check();
    } on ApiException catch (e) {
      if (!mounted || epoch != _epoch) return;
      // An unusable cursor: start over.
      if (e.code == ApiErrorCode.invalidCursor) return _load();
      setState(() {
        _loadingMore = false;
        _moreError = e;
      });
    }
  }

  void _insert(EventFile file) {
    final files = _files;
    if (files == null || files.any((f) => f.id == file.id)) return;
    _files = [file, ...files];
    _used += file.byteSize;
  }

  void _onStored(UploadedFile? stored) {
    if (stored == null || stored.eventId != widget.eventId) return;
    if (_giftOnly) _refreshGift();
    _arrived.add(stored.file);
    setState(() => _insert(stored.file));
  }

  Future<void> _pick({required bool photos}) async {
    if (_picking) return;
    _picking = true;
    final platform = ref.read(filePlatformProvider);
    final queue = ref.read(uploadQueueProvider.notifier);
    final removeLocation = _removeLocation;
    try {
      final picked = photos
          ? await platform.pickPhotos(withLocation: !removeLocation)
          : await platform.pickDocuments();
      // Also when the screen was closed meanwhile: nothing picked is lost.
      queue.add(
        widget.groupId,
        widget.eventId,
        picked,
        // Photos can be chosen as documents too.
        removeLocation: removeLocation,
      );
    } on Exception {
      // The error may name a file: it is not shown or logged.
      if (mounted) {
        showMessage(context, AppLocalizations.of(context).filesPickFailed);
      }
    } finally {
      _picking = false;
    }
  }

  /// Reads again how much room the gift has.
  void _refreshGift() => ref.invalidate(groupGiftProvider(widget.groupId));

  Future<void> _refresh() {
    _refreshGift();
    return _load();
  }

  Future<void> _openPurchase() async {
    final open = widget.onOpenPurchase;
    if (open != null) {
      await open();
    } else {
      await context.push<void>(AppRoutes.profileBilling);
    }
    // The subscription may have been bought meanwhile.
    if (mounted) await _load();
  }

  Future<void> _add() async {
    final l10n = AppLocalizations.of(context);
    if (_giftOnly) return _pick(photos: true);
    final photos = await showModalBottomSheet<bool>(
      context: context,
      // Room for large text on a small phone.
      isScrollControlled: true,
      useRootNavigator: true,
      builder: (context) => SafeArea(
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              ListTile(
                key: const Key('pick-photos'),
                leading: const Icon(AppIcons.gallery),
                title: Text(l10n.filesPickPhotos),
                onTap: () => Navigator.of(context).pop(true),
              ),
              ListTile(
                key: const Key('pick-documents'),
                leading: const Icon(AppIcons.file),
                title: Text(l10n.filesPickDocuments),
                onTap: () => Navigator.of(context).pop(false),
              ),
              const Divider(height: 1),
              StatefulBuilder(
                builder: (context, setSheetState) => SwitchListTile(
                  key: const Key('remove-location'),
                  secondary: const Icon(AppIcons.locationOff),
                  title: Text(l10n.filesRemoveLocation),
                  subtitle: Text(l10n.filesRemoveLocationNote),
                  value: _removeLocation,
                  onChanged: (value) =>
                      setSheetState(() => _removeLocation = value),
                ),
              ),
            ],
          ),
        ),
      ),
    );
    if (photos != null && mounted) await _pick(photos: photos);
  }

  Future<void> _tap(EventFile file) async {
    final l10n = AppLocalizations.of(context);
    final outcome = await ref
        .read(downloadsProvider.notifier)
        .tap(widget.groupId, widget.eventId, file);
    if (!mounted) return;
    final message = switch (outcome) {
      TapOutcome.done => null,
      TapOutcome.openFailed => l10n.filesNoAppToOpen,
      TapOutcome.goneFromPhone => l10n.filesGoneFromPhone,
      TapOutcome.permissionDenied => l10n.filesPermissionDenied,
      TapOutcome.saved => l10n.filesSaved,
    };
    if (message != null) showMessage(context, message);
  }

  List<EventFile> get _photos => [
    for (final f in _files ?? const <EventFile>[])
      if (f.kind == FileKind.photo) f,
  ];

  void _openPhoto(EventFile file) {
    final photos = _photos;
    Navigator.of(context).push<void>(
      MaterialPageRoute(
        builder: (context) => PhotoViewer(
          groupId: widget.groupId,
          eventId: widget.eventId,
          photos: photos,
          initial: photos.indexWhere((f) => f.id == file.id),
        ),
      ),
    );
  }

  /// What a long press on a photo offers.
  Future<void> _photoMenu(EventFile file) async {
    if (!file.canDelete) return;
    final l10n = AppLocalizations.of(context);
    final delete = await showModalBottomSheet<bool>(
      context: context,
      useRootNavigator: true,
      builder: (context) => SafeArea(
        child: ListTile(
          key: const Key('delete-photo'),
          leading: const Icon(AppIcons.delete),
          title: Text(l10n.filesDeletePhoto),
          onTap: () => Navigator.of(context).pop(true),
        ),
      ),
    );
    if (delete == true && mounted) await _delete(file);
  }

  Future<void> _delete(EventFile file) async {
    final l10n = AppLocalizations.of(context);
    final api = ref.read(filesApiProvider);
    final downloads = ref.read(downloadsProvider.notifier);
    final confirmed = await confirmDialog(
      context,
      title: file.kind == FileKind.photo
          ? l10n.filesDeletePhotoQuestion
          : l10n.filesDeleteQuestion,
      body: l10n.filesDeleteNote,
      confirmLabel: file.kind == FileKind.photo
          ? l10n.filesDeletePhoto
          : l10n.filesDelete,
    );
    if (!confirmed || !mounted) return;
    try {
      await api.delete(widget.groupId, widget.eventId, file.id);
    } on ApiException catch (e) {
      // Already gone counts as done.
      if (e.code != ApiErrorCode.notFound) {
        if (mounted) showMessage(context, eventErrorText(l10n, e));
        return;
      }
    }
    if (file.kind == FileKind.photo) {
      unawaited(downloads.forgetPhoto(widget.eventId, file.id));
    } else {
      downloads.cancel(file.id);
    }
    if (!mounted) return;
    // Deleting a photo of the gift frees its place.
    if (_giftOnly) _refreshGift();
    setState(() {
      final files = _files;
      if (files == null || !files.any((f) => f.id == file.id)) return;
      _files = [
        for (final f in files)
          if (f.id != file.id) f,
      ];
      _used = (_used - file.byteSize).clamp(0, _quota);
    });
    // The 404 above may also mean the event is gone.
    await _load();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    ref.listen(
      uploadQueueProvider.select((s) => s.last),
      (_, stored) => _onStored(stored),
    );
    final gift = ref.watch(groupGiftProvider(widget.groupId));
    // A gift that starts opens uploading without leaving the screen.
    ref.listen(
      groupGiftProvider(
        widget.groupId,
      ).select((s) => s.hasValue ? s.requireValue.running != null : null),
      (was, now) {
        if (was != false || now != true) return;
        ref.read(uploadQueueProvider.notifier).retryUnpaid(widget.groupId);
        unawaited(_load());
      },
    );
    final giftFull = _giftOnly && (gift.value?.running?.full ?? false);
    return ScreenshotsAllowed(
      child: Scaffold(
        appBar: AppBar(title: Text(l10n.filesTitle)),
        floatingActionButton:
            _canUpload && _files != null && !_blocked && !giftFull
            ? FloatingActionButton.extended(
                key: const Key('add-files'),
                onPressed: _add,
                icon: const Icon(AppIcons.add),
                label: Text(l10n.filesAdd),
              )
            : null,
        body: SafeArea(
          child: RefreshIndicator(
            onRefresh: _refresh,
            child: CustomScrollView(
              physics: const AlwaysScrollableScrollPhysics(),
              slivers: [
                SliverPadding(
                  padding: EdgeInsets.fromLTRB(
                    tokens.pageMargin,
                    tokens.pageMargin,
                    tokens.pageMargin,
                    0,
                  ),
                  sliver: SliverList.list(children: _head(context)),
                ),
                SliverPadding(
                  padding: EdgeInsets.symmetric(horizontal: tokens.pageMargin),
                  sliver: _grid(context),
                ),
                SliverPadding(
                  padding: EdgeInsets.fromLTRB(
                    tokens.pageMargin,
                    tokens.spaceMd,
                    tokens.pageMargin,
                    // Room under the button.
                    88,
                  ),
                  sliver: SliverList.list(children: _rest(context)),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _grid(BuildContext context) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final photos = _photos;
    final downloads = ref.read(downloadsProvider.notifier);
    return SliverGrid.builder(
      gridDelegate: SliverGridDelegateWithMaxCrossAxisExtent(
        // Three on a phone.
        maxCrossAxisExtent: 140,
        mainAxisSpacing: tokens.spaceXs,
        crossAxisSpacing: tokens.spaceXs,
      ),
      itemCount: photos.length,
      itemBuilder: (context, index) {
        final file = photos[index];
        return PhotoTile(
          key: Key('file-${file.id}'),
          eventId: widget.eventId,
          file: file,
          onDownload: () =>
              downloads.fetchPhoto(widget.groupId, widget.eventId, file),
          onOpen: () => _openPhoto(file),
          onLongPress: () => _photoMenu(file),
        );
      },
    );
  }

  /// «دانلود همه» while a photo is missing, and the way to stop it.
  Widget _downloadAll(BuildContext context, List<EventFile> photos) {
    final l10n = AppLocalizations.of(context);
    final state = ref.watch(downloadsProvider);
    final downloads = ref.read(downloadsProvider.notifier);
    if (state.batchEventId == widget.eventId) {
      return TextButton.icon(
        key: const Key('stop-downloads'),
        onPressed: downloads.stopAllPhotos,
        icon: const Icon(AppIcons.close),
        label: Text(l10n.filesStopDownloads),
      );
    }
    final missing = [
      for (final f in photos)
        if (!state.photos.containsKey(f.id)) f,
    ];
    if (missing.isEmpty) return const SizedBox.shrink();
    return TextButton.icon(
      key: const Key('download-all'),
      onPressed: state.batchEventId != null
          ? null
          : () => downloads.fetchAllPhotos(
              widget.groupId,
              widget.eventId,
              missing,
            ),
      icon: const Icon(AppIcons.download),
      label: Text(
        l10n.filesDownloadAll(
          fileSizeText(
            l10n,
            missing.fold(0, (sum, file) => sum + file.byteSize),
          ),
        ),
      ),
    );
  }

  /// The list said so, or an upload of this account was refused for it.
  bool get _blocked =>
      _needsSubscription ||
      ref
          .watch(uploadQueueProvider)
          .items
          .any((i) => i.error?.code == ApiErrorCode.mediaNotPaid);

  Widget _notice(
    BuildContext context, {
    required Key key,
    required List<Widget> children,
  }) {
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Container(
      key: key,
      margin: EdgeInsets.only(bottom: tokens.spaceMd),
      padding: EdgeInsets.all(tokens.spaceMd),
      decoration: BoxDecoration(
        color: scheme.secondaryContainer,
        borderRadius: BorderRadius.circular(tokens.radiusMd),
      ),
      child: DefaultTextStyle.merge(
        style: AppTypography.bodyMd.copyWith(
          color: scheme.onSecondaryContainer,
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: children,
        ),
      ),
    );
  }

  /// How far the gift reaches. Its numbers come from the server; without them
  /// only the rule is shown.
  Widget _giftNotice(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final gift = ref.watch(groupGiftProvider(widget.groupId)).value?.running;
    return _notice(
      context,
      key: const Key('files-gift'),
      children: [
        if (gift != null) ...[
          Text(
            l10n.giftRunning(formatJalaliDay(l10n, gift.validUntil.toLocal())),
          ),
          Text(l10n.giftPhotosLeft(gift.photosLeft, gift.photosMax)),
        ],
        Text(
          gift != null && gift.full
              ? l10n.errorGiftFull
              : l10n.giftFilesPhotosOnly,
        ),
      ],
    );
  }

  Widget _subscriptionNotice(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    // Only a build with a store has a purchase screen to offer.
    final canBuy = ref.watch(billingClientProvider).supported;
    return _notice(
      context,
      key: const Key('files-media-not-paid'),
      children: [
        Text(l10n.filesUploadNeedsSubscription),
        if (canBuy) ...[
          SizedBox(height: tokens.spaceSm),
          Align(
            alignment: AlignmentDirectional.centerStart,
            child: FilledButton(
              key: const Key('files-open-purchase'),
              onPressed: _openPurchase,
              child: Text(l10n.filesUploadNeedsSubscriptionAction),
            ),
          ),
        ],
        if (ref.watch(giftEntryProvider(widget.groupId))) ...[
          SizedBox(height: tokens.spaceSm),
          Align(
            alignment: AlignmentDirectional.centerStart,
            child: OutlinedButton.icon(
              key: const Key('files-gift-entry'),
              onPressed: () => context.push(AppRoutes.groupGift),
              icon: const Icon(AppIcons.gift),
              label: Text(l10n.giftCodeAction),
            ),
          ),
        ],
      ],
    );
  }

  /// Everything above the photos.
  List<Widget> _head(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final muted = AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant);
    final files = _files;
    final photos = _photos;
    final error = _error;
    if (_unsupported) {
      return [Text(l10n.filesUnsupported, textAlign: TextAlign.center)];
    }
    return [
      if (error != null) ...[
        Text(
          eventErrorText(l10n, error),
          textAlign: TextAlign.center,
          style: AppTypography.bodyMd.copyWith(color: scheme.error),
        ),
        TextButton(
          key: const Key('retry-files'),
          onPressed: _load,
          child: Text(l10n.retryButton),
        ),
      ],
      if (files == null && error == null)
        const Center(child: CircularProgressIndicator()),
      if (files != null) ...[
        // Below the files once there are some.
        if (files.isEmpty) ...[
          Text(l10n.filesPrivacyNote, style: muted),
          SizedBox(height: tokens.spaceMd),
        ],
        Text(
          l10n.filesSpace(
            fileSizeText(l10n, _used),
            fileSizeText(l10n, _quota),
          ),
          key: const Key('files-space'),
          style: AppTypography.labelSm,
        ),
        SizedBox(height: tokens.spaceXs),
        LinearProgressIndicator(
          value: _quota <= 0 ? 0.0 : (_used / _quota).clamp(0.0, 1.0),
        ),
        SizedBox(height: tokens.spaceMd),
      ],
      if (_blocked)
        _subscriptionNotice(context)
      else if (_giftOnly)
        _giftNotice(context),
      _UploadSection(eventId: widget.eventId),
      if (files != null && files.isEmpty)
        Padding(
          padding: EdgeInsets.all(tokens.spaceLg),
          child: Text(l10n.filesEmpty, textAlign: TextAlign.center),
        ),
      if (photos.isNotEmpty) ...[
        if (photos.any((f) => f.canDelete))
          Text(l10n.filesDeletePhotoHint, style: muted),
        Align(
          alignment: AlignmentDirectional.centerStart,
          child: _downloadAll(context, photos),
        ),
      ],
    ];
  }

  /// Music, documents and the way to older files.
  List<Widget> _rest(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final files = _files;
    if (_unsupported) return const [];
    return [
      for (final file in files ?? const <EventFile>[])
        if (file.kind != FileKind.photo)
          _FileCard(
            key: Key('file-${file.id}'),
            file: file,
            onTap: () => _tap(file),
            onDelete: file.canDelete ? () => _delete(file) : null,
          ),
      if (_moreError case final more?)
        Text(
          eventErrorText(l10n, more),
          textAlign: TextAlign.center,
          style: AppTypography.bodyMd.copyWith(color: scheme.error),
        ),
      if (files != null && _nextCursor != null)
        _loadingMore
            ? const Center(child: CircularProgressIndicator())
            : TextButton(
                key: const Key('more-files'),
                onPressed: _loadMore,
                child: Text(l10n.filesLoadMore),
              ),
      if (files != null && files.isNotEmpty) ...[
        SizedBox(height: tokens.spaceMd),
        Text(
          l10n.filesPrivacyNote,
          style: AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant),
        ),
      ],
    ];
  }
}

/// A song or a document.
class _FileCard extends ConsumerWidget {
  const _FileCard({
    required this.file,
    required this.onTap,
    required this.onDelete,
    super.key,
  });

  final EventFile file;
  final VoidCallback onTap;

  /// Null when the caller may not delete it.
  final VoidCallback? onDelete;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final download = ref.watch(
      downloadsProvider.select((s) => s.active[file.id]),
    );
    final saved = ref.watch(
      downloadsProvider.select((s) => s.saved.contains(file.id)),
    );
    final running = download != null && !download.failed;
    final muted = AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant);
    final icon = Icon(switch (file.kind) {
      FileKind.photo => AppIcons.gallery,
      FileKind.music => AppIcons.music,
      FileKind.file => AppIcons.file,
    }, color: scheme.onSurfaceVariant);
    return Card(
      margin: EdgeInsets.only(bottom: tokens.spaceSm),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: running ? null : onTap,
        child: Padding(
          padding: EdgeInsets.all(tokens.spaceSm),
          child: Row(
            children: [
              ClipRRect(
                borderRadius: BorderRadius.circular(tokens.radiusMd),
                child: ColoredBox(
                  color: scheme.surfaceContainerHigh,
                  child: SizedBox.square(dimension: 56, child: icon),
                ),
              ),
              SizedBox(width: tokens.spaceMd),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      _isolated(safeFileName(file.name, file.contentType)),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: AppTypography.labelLg,
                    ),
                    Text(
                      [
                        fileSizeText(l10n, file.byteSize),
                        _isolated(file.uploadedByName ?? l10n.deletedMember),
                        formatJalaliDay(l10n, file.createdAt.toLocal()),
                      ].join(' • '),
                      style: muted,
                    ),
                    if (download != null && !download.failed) ...[
                      SizedBox(height: tokens.spaceXs),
                      LinearProgressIndicator(value: download.progress),
                    ],
                    if (download != null && download.failed)
                      Text(
                        download.error == null
                            ? l10n.filesSaveFailed
                            : eventErrorText(l10n, download.error!),
                        style: muted.copyWith(color: scheme.error),
                      ),
                    if (saved && download == null)
                      Text(l10n.filesOnPhone, style: muted),
                  ],
                ),
              ),
              if (running)
                IconButton(
                  key: Key('cancel-download-${file.id}'),
                  tooltip: l10n.cancelButton,
                  onPressed: () =>
                      ref.read(downloadsProvider.notifier).cancel(file.id),
                  icon: const Icon(AppIcons.close),
                )
              else if (download != null)
                TextButton(onPressed: onTap, child: Text(l10n.retryButton))
              else
                Icon(
                  saved ? AppIcons.check : AppIcons.download,
                  color: scheme.primary,
                  semanticLabel: saved ? l10n.filesOpen : l10n.filesDownload,
                ),
              if (onDelete != null)
                IconButton(
                  key: Key('delete-${file.id}'),
                  tooltip: l10n.filesDelete,
                  onPressed: onDelete,
                  icon: const Icon(AppIcons.delete),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

/// This event's part of the upload queue.
class _UploadSection extends ConsumerWidget {
  const _UploadSection({required this.eventId});

  final String eventId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final items = [
      for (final item in ref.watch(uploadQueueProvider).items)
        if (item.eventId == eventId) item,
    ];
    if (items.isEmpty) return const SizedBox.shrink();
    final muted = AppTypography.bodySm.copyWith(color: scheme.onSurfaceVariant);
    final queue = ref.read(uploadQueueProvider.notifier);
    return Column(
      key: const Key('upload-queue'),
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(l10n.filesUploading, style: AppTypography.titleMd),
        Text(l10n.filesUploadKeepsGoing, style: muted),
        for (final item in items)
          ListTile(
            // Two files may have the same name.
            key: Key('upload-${item.uploadId}'),
            contentPadding: EdgeInsets.zero,
            title: Text(
              _isolated(item.name),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
            ),
            subtitle: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  switch (item.status) {
                    UploadStatus.queued => l10n.filesQueued,
                    UploadStatus.preparing => l10n.filesPreparing,
                    UploadStatus.uploading => l10n.filesSending,
                    UploadStatus.waiting => l10n.filesWaiting,
                    UploadStatus.failed => uploadErrorText(l10n, item.error),
                  },
                  style: item.status == UploadStatus.failed
                      ? muted.copyWith(color: scheme.error)
                      : muted,
                ),
                if (item.status == UploadStatus.uploading)
                  LinearProgressIndicator(value: item.progress),
              ],
            ),
            trailing: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                if (item.status == UploadStatus.failed && item.path.isNotEmpty)
                  TextButton(
                    key: Key('retry-upload-${item.name}'),
                    onPressed: () => queue.retry(item.uploadId),
                    child: Text(l10n.retryButton),
                  ),
                IconButton(
                  key: Key('remove-upload-${item.name}'),
                  tooltip: l10n.filesRemoveFromQueue,
                  onPressed: () => queue.remove(item.uploadId),
                  icon: const Icon(AppIcons.close),
                ),
              ],
            ),
          ),
        SizedBox(height: tokens.spaceMd),
      ],
    );
  }
}

/// Why a file was not shared; null means the phone could not read it.
String uploadErrorText(AppLocalizations l10n, ApiException? error) =>
    switch (error?.code) {
      null => l10n.filesReadFailed,
      ApiErrorCode.tooLarge => l10n.errorFileTooLarge,
      ApiErrorCode.limitReached => l10n.errorFileLimit,
      ApiErrorCode.notEditable => l10n.filesNotEditable,
      _ => eventErrorText(l10n, error!),
    };
