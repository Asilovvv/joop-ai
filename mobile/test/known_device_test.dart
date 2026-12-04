import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:joop_mobile/core/api_client.dart';
import 'package:joop_mobile/data/joop_repository.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// The server's «known» note is kept on the device, survives logout and goes back with the next login.
void main() {
  test('the known note from a login goes back with the next login, after logout too', () async {
    SharedPreferences.setMockInitialValues({});
    final sent = <Map<String, dynamic>>[];
    final api = ApiClient(
      baseUrl: 'http://10.0.2.2:8000',
      httpClient: MockClient((request) async {
        sent.add(jsonDecode(request.body) as Map<String, dynamic>);
        return http.Response(
            jsonEncode({
              'token': 't${sent.length}',
              'known': 'note${sent.length}',
              'business': {'name': 'Ак-Тиш', 'slug': 'aktish'},
              'who': 'Владелец',
              'role': 'owner',
            }),
            200,
            headers: {'content-type': 'application/json; charset=utf-8'});
      }),
    );
    final repo = JoopRepository(api);
    await repo.login('aktish', 'secret-pass');
    expect(sent.first['known'], '');
    await repo.logout();
    await repo.login('aktish', 'secret-pass');
    expect(sent.last['known'], 'note1');
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getString('joop_known'), 'note2');
  });
}
