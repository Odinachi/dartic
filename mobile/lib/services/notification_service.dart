import 'dart:io';

import 'package:flutter_local_notifications/flutter_local_notifications.dart';

import 'package:firebase_messaging/firebase_messaging.dart';

class NotificationService {
  /// FCM topic every install joins; must match TOPIC on the server.
  static const broadcastTopic = 'all';

  static final NotificationService _instance = NotificationService._internal();
  factory NotificationService() => _instance;
  NotificationService._internal();

  final FlutterLocalNotificationsPlugin _flutterLocalNotificationsPlugin =
      FlutterLocalNotificationsPlugin();
  final FirebaseMessaging _firebaseMessaging = FirebaseMessaging.instance;

  Future<void> init() async {
    const AndroidInitializationSettings initializationSettingsAndroid =
        AndroidInitializationSettings('@mipmap/ic_launcher');

    final DarwinInitializationSettings initializationSettingsIOS =
        DarwinInitializationSettings(
      requestAlertPermission: true,
      requestBadgePermission: true,
      requestSoundPermission: true,
    );

    final InitializationSettings initializationSettings =
        InitializationSettings(
      android: initializationSettingsAndroid,
      iOS: initializationSettingsIOS,
    );

    await _flutterLocalNotificationsPlugin.initialize(
      initializationSettings,
      onDidReceiveNotificationResponse: (NotificationResponse response) {
        // Handle notification tapped logic here if needed
      },
    );
    // await requestPermissions();
    await _initFirebaseMessaging();
  }

  Future<void> requestPermissions() async {
    await _flutterLocalNotificationsPlugin
        .resolvePlatformSpecificImplementation<
            IOSFlutterLocalNotificationsPlugin>()
        ?.requestPermissions(
          alert: true,
          badge: true,
          sound: true,
        );
  }

  Future<void> _initFirebaseMessaging() async {
    // Request permissions for iOS
    await _firebaseMessaging.requestPermission();
    await _subscribeToBroadcasts();

    // Handle foreground messages
    FirebaseMessaging.onMessage.listen((RemoteMessage message) {
      _showFirebaseNotification(message);
    });

    // Handle background & terminated state notification taps
    FirebaseMessaging.onMessageOpenedApp.listen((RemoteMessage message) {
      // Handle notification tap logic here if needed
    });

    // Optionally handle background messages (must be a top-level function)
    // See Firebase Messaging docs for background handler setup
  }

  /// Joins the topic the server's weekly notification is sent to
  /// (landing_page/api/weekly_notifications.py). On iOS this needs the APNs
  /// token, which can arrive a moment after permission is granted, so retry
  /// briefly. Failures are ignored; the next app launch tries again.
  Future<void> _subscribeToBroadcasts() async {
    for (final delay in const [0, 3, 10]) {
      if (delay > 0) await Future.delayed(Duration(seconds: delay));
      try {
        if (Platform.isIOS && await _firebaseMessaging.getAPNSToken() == null) {
          continue;
        }
        await _firebaseMessaging.subscribeToTopic(broadcastTopic);
        return;
      } catch (_) {}
    }
  }

  void _showFirebaseNotification(RemoteMessage message) {
    final notification = message.notification;
    if (notification != null) {
      showNotification(
        id: notification.hashCode,
        title: notification.title ?? '',
        body: notification.body ?? '',
        payload: message.data.toString(),
      );
    }
  }

  Future<void> showNotification({
    required int id,
    required String title,
    required String body,
    String? payload,
  }) async {
    const AndroidNotificationDetails androidPlatformChannelSpecifics =
        AndroidNotificationDetails(
      'default_channel_id',
      'Default Channel',
      channelDescription: 'This is the default channel for notifications.',
      importance: Importance.max,
      priority: Priority.high,
      showWhen: true,
    );

    const DarwinNotificationDetails iOSPlatformChannelSpecifics =
        DarwinNotificationDetails();

    const NotificationDetails platformChannelSpecifics = NotificationDetails(
      android: androidPlatformChannelSpecifics,
      iOS: iOSPlatformChannelSpecifics,
    );

    await _flutterLocalNotificationsPlugin.show(
      id,
      title,
      body,
      platformChannelSpecifics,
      payload: payload,
    );
  }
}
