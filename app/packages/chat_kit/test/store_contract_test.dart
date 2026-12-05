import 'package:chat_kit/chat_kit.dart';
import 'package:chat_kit/testing.dart';

void main() {
  chatStoreContractTests(() async => MemoryChatStore());
}
