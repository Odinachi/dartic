import 'dart:async';
import 'dart:io' show Platform;

import 'package:flutter/foundation.dart';
import 'package:google_mobile_ads/google_mobile_ads.dart';

enum RewardedAdResult {
  /// The user watched to the end. The server unlocks the solution when
  /// Google's callback arrives; watch the wallet for it.
  earned,

  /// The user closed the ad early.
  dismissed,

  /// No ad could be loaded or shown (no fill, no consent, offline, ...).
  unavailable,
}

/// Rewarded ads that unlock a DSA solution, through AdMob.
///
/// The reward is granted server-side: each ad carries server-side
/// verification options (user id = Firebase uid, custom data = problem id),
/// and when the user earns the reward Google calls GET /api/admob/ssv
/// (landing_page/api/ad_reward.py), which adds the problem to the wallet's
/// `unlocked` list. The app never unlocks anything itself.
///
/// Setup (see README → Rewarded ads):
/// - AdMob app ids in AndroidManifest.xml and Info.plist (Google's sample
///   ids are there until you replace them);
/// - rewarded ad unit ids passed with
///   --dart-define=ADMOB_REWARDED_ANDROID=… / ADMOB_REWARDED_IOS=…;
/// - server-side verification turned on for those ad units, with the
///   callback URL https://dartic.odinachi.space/api/admob/ssv.
///
/// Debug builds without ad unit ids use Google's sample units. They show
/// test ads but Google never sends their callbacks, so nothing unlocks.
class RewardedAdService {
  static const _androidUnit = String.fromEnvironment('ADMOB_REWARDED_ANDROID');
  static const _iosUnit = String.fromEnvironment('ADMOB_REWARDED_IOS');
  static const _sampleAndroidUnit = 'ca-app-pub-3940256099942544/5224354917';
  static const _sampleIosUnit = 'ca-app-pub-3940256099942544/1712485313';

  Future<bool>? _ready;

  String? get _adUnitId {
    if (kIsWeb || !(Platform.isAndroid || Platform.isIOS)) return null;
    final id = Platform.isIOS ? _iosUnit : _androidUnit;
    if (id.isNotEmpty) return id;
    if (!kDebugMode) return null;
    return Platform.isIOS ? _sampleIosUnit : _sampleAndroidUnit;
  }

  /// False when this build has no rewarded ad unit for the platform.
  bool get isAvailable => _adUnitId != null;

  /// Asks for ad consent where the law requires it (Google's consent form,
  /// shown at most once), then starts the SDK. Runs once.
  Future<bool> _prepare() => _ready ??= () async {
        final done = Completer<void>();
        ConsentInformation.instance.requestConsentInfoUpdate(
          ConsentRequestParameters(),
          () => ConsentForm.loadAndShowConsentFormIfRequired(
              (_) => done.complete()),
          (_) => done.complete(),
        );
        await done.future;
        if (!await ConsentInformation.instance.canRequestAds()) {
          _ready = null; // ask again next time
          return false;
        }
        await MobileAds.instance.initialize();
        return true;
      }();

  /// Loads and shows a rewarded ad that unlocks [problemId] for [uid].
  Future<RewardedAdResult> showForSolution({
    required String uid,
    required String problemId,
  }) async {
    final adUnitId = _adUnitId;
    if (adUnitId == null) return RewardedAdResult.unavailable;
    try {
      if (!await _prepare()) return RewardedAdResult.unavailable;
      final ad = await _load(adUnitId);
      if (ad == null) return RewardedAdResult.unavailable;
      await ad.setServerSideOptions(
          ServerSideVerificationOptions(userId: uid, customData: problemId));
      return await _show(ad);
    } catch (e) {
      if (kDebugMode) print('[RewardedAd] $e');
      return RewardedAdResult.unavailable;
    }
  }

  Future<RewardedAd?> _load(String adUnitId) {
    final loaded = Completer<RewardedAd?>();
    RewardedAd.load(
      adUnitId: adUnitId,
      request: const AdRequest(),
      rewardedAdLoadCallback: RewardedAdLoadCallback(
        onAdLoaded: loaded.complete,
        onAdFailedToLoad: (error) {
          if (kDebugMode) print('[RewardedAd] load failed: $error');
          loaded.complete(null);
        },
      ),
    );
    return loaded.future
        .timeout(const Duration(seconds: 20), onTimeout: () => null);
  }

  Future<RewardedAdResult> _show(RewardedAd ad) {
    final closed = Completer<RewardedAdResult>();
    var earned = false;
    ad.fullScreenContentCallback = FullScreenContentCallback(
      onAdDismissedFullScreenContent: (ad) {
        ad.dispose();
        if (!closed.isCompleted) {
          closed.complete(
              earned ? RewardedAdResult.earned : RewardedAdResult.dismissed);
        }
      },
      onAdFailedToShowFullScreenContent: (ad, error) {
        ad.dispose();
        if (!closed.isCompleted) closed.complete(RewardedAdResult.unavailable);
      },
    );
    ad.show(onUserEarnedReward: (_, __) => earned = true);
    return closed.future;
  }
}
