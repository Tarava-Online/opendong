import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/weight.dart';
import '../../groups/group_providers.dart';
import '../../l10n/gen/app_localizations.dart';
import '../auth/auth_widgets.dart';
import 'group_widgets.dart';
import 'open_group.dart';

/// Name and own weight; on success the new group's page is opened.
class CreateGroupForm extends ConsumerStatefulWidget {
  const CreateGroupForm({super.key});

  @override
  ConsumerState<CreateGroupForm> createState() => _CreateGroupFormState();
}

class _CreateGroupFormState extends ConsumerState<CreateGroupForm>
    with AuthFormState<CreateGroupForm> {
  final _name = TextEditingController();
  int _weight = kDefaultWeight;

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  Future<void> _create() async {
    final openGroup = groupPageOpener(context);
    String? created;
    // Not gated on `mounted`: the redirect may have removed this form already.
    await submit(() async {
      created = await ref
          .read(groupsControllerProvider.notifier)
          .createGroup(name: _name.text.trim(), myWeightPermille: _weight);
    });
    openGroup(created);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    return Form(
      key: formKey,
      child: AuthCard(
        children: [
          AuthTextField(
            label: l10n.groupNameLabel,
            controller: _name,
            textInputAction: TextInputAction.done,
            validator: (v) => groupNameValidator(l10n, v),
          ),
          WeightPicker(
            label: l10n.myWeightLabel,
            initialValue: kDefaultWeight,
            allowCustom: false,
            onChanged: (value) => _weight = value ?? kDefaultWeight,
          ),
          if (error != null) AuthErrorBanner(error: error!),
          AuthSubmitButton(
            label: l10n.createGroupButton,
            busy: busy,
            onPressed: _create,
          ),
        ],
      ),
    );
  }
}

class CreateGroupScreen extends StatelessWidget {
  const CreateGroupScreen({super.key});

  @override
  Widget build(BuildContext context) => AuthPage(
    appBar: AppBar(title: Text(AppLocalizations.of(context).createGroupTitle)),
    children: const [CreateGroupForm()],
  );
}
