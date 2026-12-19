import 'package:dongino/api/api_error.dart';
import 'package:dongino/api/event_models.dart';
import 'package:dongino/api/group_models.dart';
import 'package:dongino/config/app_config.dart';
import 'package:dongino/events/event_logic.dart';
import 'package:dongino/features/events/event_format.dart';
import 'package:dongino/l10n/gen/app_localizations.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/events.dart';
import '../helpers/groups.dart';

void main() {
  final fa = lookupAppLocalizations(const Locale('fa'));
  final en = lookupAppLocalizations(const Locale('en'));

  group('phase', () {
    test('every phase has its own label', () {
      for (final l10n in [fa, en]) {
        final labels = {
          for (final p in EventPhase.values) phaseLabel(l10n, p),
        };
        expect(labels, hasLength(EventPhase.values.length));
      }
      expect(phaseLabel(fa, EventPhase.active), 'در جریان');
      expect(phaseLabel(en, EventPhase.finalized), 'Finalized');
    });

    test('the filters cover every phase once', () {
      final phases = [for (final f in EventFilter.values) ...f.phases];
      expect(phases, unorderedEquals(EventPhase.values));
    });
  });

  group('Jalali dates', () {
    String range(String start, [String? end, AppLocalizations? l10n]) =>
        formatEventDates(
          l10n ?? fa,
          parseDay(start),
          end == null ? null : parseDay(end),
        );

    test('one day', () {
      expect(range('2026-11-25'), '۴ آذر ۱۴۰۵');
      expect(range('2026-11-25', '2026-11-25'), '۴ آذر ۱۴۰۵');
      expect(range('2026-11-25', null, en), '4 Azar 1405');
    });

    test('names the month and year once when they are shared', () {
      expect(range('2026-12-01', '2026-12-03'), '۱۰ تا ۱۲ آذر ۱۴۰۵');
      expect(range('2026-11-20', '2026-12-01'), '۲۹ آبان تا ۱۰ آذر ۱۴۰۵');
      expect(
        range('2027-03-20', '2027-03-21'),
        '۲۹ اسفند ۱۴۰۵ تا ۱ فروردین ۱۴۰۶',
      );
    });

    test('wire dates round-trip', () {
      expect(wireDay(parseDay('2026-01-05')), '2026-01-05');
      expect(() => parseDay('2026-1-5'), throwsFormatException);
    });

    test('today is the day in Tehran', () {
      expect(
        tehranToday(DateTime.utc(2026, 11, 24, 20, 29)),
        DateTime.utc(2026, 11, 24),
      );
      expect(
        tehranToday(DateTime.utc(2026, 11, 24, 20, 30)),
        DateTime.utc(2026, 11, 25),
      );
    });
  });

  group('validation', () {
    final start = DateTime.utc(2026, 1, 1);

    test('dates follow the contract', () {
      expect(checkEventDates(start, null), isNull);
      expect(checkEventDates(start, start), isNull);
      expect(
        checkEventDates(start, start.add(const Duration(days: 90))),
        isNull,
      );
      expect(
        checkEventDates(start, start.add(const Duration(days: 91))),
        DateProblem.tooLong,
      );
      expect(
        checkEventDates(start, start.subtract(const Duration(days: 1))),
        DateProblem.endBeforeStart,
      );
      expect(
        checkEventDates(DateTime.utc(1999, 12, 31), null),
        DateProblem.outOfRange,
      );
      expect(
        checkEventDates(DateTime.utc(2101), null),
        DateProblem.outOfRange,
      );
    });

    test('names allow ZWNJ but no controls or bidi marks', () {
      expect(isValidEventText('کوه‌نوردی', 64), isTrue);
      expect(isValidEventText('   ', 64), isFalse);
      expect(isValidEventText('a' * 64, 64), isTrue);
      expect(isValidEventText('a' * 65, 64), isFalse);
      for (final rune in [0x0A, 0x200F, 0x202E, 0x2066, 0xFEFF]) {
        expect(
          isValidEventText('a${String.fromCharCode(rune)}b', 64),
          isFalse,
          reason: '$rune',
        );
      }
    });

    test('a point keeps six decimals and needs both values', () {
      expect(MapPoint(35.12345678, 51.4).latitude, 35.123457);
      expect(MapPoint.of(35, null), isNull);
      expect(MapPoint.of(null, 51), isNull);
    });

    test('only an https tile server is used', () {
      expect(
        AppConfig.usableTileUrl('https://t.example.org/{z}/{x}/{y}.png'),
        'https://t.example.org/{z}/{x}/{y}.png',
      );
      expect(
        AppConfig.usableTileUrl('HTTPS://t.example.org/{z}/{x}/{y}.png'),
        'HTTPS://t.example.org/{z}/{x}/{y}.png',
      );
      expect(AppConfig.usableTileUrl(''), AppConfig.defaultMapTileUrl);
      for (final url in [
        'http://t.example.org/{z}/{x}/{y}.png',
        'https:///{z}/{x}/{y}.png',
        'https://t.example.org/tiles.png',
        'tiles',
      ]) {
        expect(AppConfig.usableTileUrl(url), isEmpty, reason: url);
      }
    });

    test('maps links', () {
      expect(mapsUri(), isNull);
      expect(
        mapsUri(point: MapPoint(35.7, 51.4)).toString(),
        'geo:35.7,51.4?q=35.7,51.4',
      );
      expect(mapsUri(label: 'a (b)&c').toString(), contains('%28b%29%26c'));
    });
  });

  group('participants', () {
    final event = EventDetail.fromJson(eventJson());
    final people = [for (final p in twoHouseholds()) Person.fromJson(p)];

    test('households follow the effective bearer, who comes first', () {
      final households = groupAttendees(
        EventDetail.fromJson(
          eventJson(
            attendees: [
              attendeeJson('p3', bearer: 'p1'),
              attendeeJson('p1'),
              attendeeJson('p4', bearer: 'p2', bearerOverride: 'p2'),
            ],
          ),
        ).attendees,
      );
      expect(households.map((h) => h.bearerPersonId), ['p1', 'p2']);
      expect(households.first.attendees.map((a) => a.personId), ['p1', 'p3']);
      expect(households.first.bearerAttends, isTrue);
      expect(households.last.bearerAttends, isFalse);
    });

    test('bearers are members bearing their own share', () {
      expect(eligibleEventBearers(people).map((p) => p.id), ['p1', 'p2']);
    });

    for (final (title, person, me, current, offered) in [
      ('a dependent: guardian and payer', 'p4', 'p1', null, ['p1']),
      ('a dependent: and the caller', 'p4', 'p2', null, ['p1', 'p2']),
      ('a member paid for: the payer', 'p3', 'p3', null, ['p1']),
      ('a member: themself', 'p2', 'p3', null, ['p2']),
      ('a member: themself and the caller', 'p2', 'p1', null, ['p1', 'p2']),
      ('the stored override stays', 'p2', 'p3', 'p1', ['p1', 'p2']),
      ('also one who cannot bear a share', 'p2', 'p2', 'p3', ['p2', 'p3']),
    ]) {
      test('override bearers, $title', () {
        expect(
          overrideBearers(
            people,
            personId: person,
            myPersonId: me,
            current: current,
          ).map((p) => p.id),
          offered,
        );
      });
    }

    test('sponsors must also attend', () {
      expect(eligibleSponsors(people, event).map((p) => p.id), ['p1']);
    });

    test('the organizer goes to another attending member', () {
      expect(organizerCandidates(event).map((a) => a.personId), ['p3']);
    });

    test('an attendance keeps its overrides when the set is replaced', () {
      final attendee = EventAttendee.fromJson(
        attendeeJson('p4', weight: 250, weightOverride: 250),
      );
      expect(attendee.toInput().toJson(), {
        'person_id': 'p4',
        'weight_permille': 250,
      });
    });
  });

  group('permissions', () {
    List<EventAction> actions(String status, {bool manage = true}) =>
        eventActions(
          EventCapabilities.fromJson(
            capabilitiesJson(status, manage: manage),
          ),
        );

    test('the menu follows the capability fields', () {
      expect(actions('draft'), [
        EventAction.edit,
        EventAction.publish,
        EventAction.transfer,
        EventAction.cancel,
        EventAction.delete,
      ]);
      expect(actions('scheduled'), [
        EventAction.edit,
        EventAction.finalize,
        EventAction.transfer,
        EventAction.cancel,
      ]);
      expect(actions('finalized'), [EventAction.reopen, EventAction.cover]);
      expect(actions('cancelled'), isEmpty);
      expect(actions('scheduled', manage: false), isEmpty);
    });

    test('a cover that may only be removed has its own entry', () {
      List<EventAction> withCover(String status, {bool manage = true}) =>
          eventActions(
            EventCapabilities.fromJson(
              capabilitiesJson(status, manage: manage),
            ),
            hasCover: true,
          );

      expect(withCover('cancelled'), [EventAction.removeCover]);
      expect(withCover('cancelled', manage: false), isEmpty);
      // Where it may be replaced, removing stays inside that entry.
      expect(withCover('finalized'), [EventAction.reopen, EventAction.cover]);
      expect(withCover('scheduled'), isNot(contains(EventAction.removeCover)));
    });

    test('without can_remove_cover, removing follows editing', () {
      for (final status in ['finalized', 'cancelled']) {
        final old = {...capabilitiesJson(status)}..remove('can_remove_cover');
        final may = EventCapabilities.fromJson(old);
        expect(may.canRemoveCover, may.canEditCover);
      }
    });

    test('a finalized event has read-only participants', () {
      expect(canEditParticipants(EventDetail.fromJson(eventJson())), isTrue);
      expect(
        canEditParticipants(
          EventDetail.fromJson(eventJson(status: 'finalized')),
        ),
        isFalse,
      );
    });
  });

  group('errors', () {
    const codes = [
      ApiErrorCode.invalidEventName,
      ApiErrorCode.invalidDates,
      ApiErrorCode.invalidLocation,
      ApiErrorCode.invalidCursor,
      ApiErrorCode.invalidBearer,
      ApiErrorCode.invalidSponsor,
      ApiErrorCode.invalidOrganizer,
      ApiErrorCode.invalidTransition,
      ApiErrorCode.notEditable,
      ApiErrorCode.eventNotStarted,
      ApiErrorCode.noAttendees,
      ApiErrorCode.wouldLoseAccess,
      ApiErrorCode.limitReached,
      ApiErrorCode.notFound,
    ];

    test('every event code has its own message', () {
      for (final l10n in [fa, en]) {
        final messages = {
          for (final code in codes) eventErrorText(l10n, ApiException(code)),
        };
        expect(messages, hasLength(codes.length));
        expect(messages, isNot(contains(l10n.errorUnknown)));
      }
    });

    test('not_found means the event on event screens', () {
      expect(
        eventErrorText(en, const ApiException(ApiErrorCode.notFound)),
        'Event not found or not visible to you',
      );
    });
  });
}
