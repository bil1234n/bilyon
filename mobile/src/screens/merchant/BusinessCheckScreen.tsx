/** The green tick: a photo of the trade licence, its number and the tax number. A person looks at it. */
import React, {useCallback, useEffect, useState} from 'react';
import {View} from 'react-native';
import type {BusinessCheck} from '../../api/client';
import {relativeTime} from '../../lib/format';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Banner, Button, EmptyState, Screen, SkeletonList, Text, TextField} from '../../ui/components';
import {DocumentPhoto, IdDocument} from '../account/AccountExtrasScreens';
import {errorText} from '../errors';

export function BusinessCheckScreen({navigation, route}: MainScreenProps<'BusinessCheck'>): React.JSX.Element {
  const {id, name} = route.params;
  const {api, onEvent} = useApp();
  const [check, setCheck] = useState<BusinessCheck | null>(null);
  const [form, setForm] = useState({legal_name: '', tax_id: '', licence_number: ''});
  const [doc, setDoc] = useState<IdDocument | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{code?: string; text: string} | null>(null);

  const load = useCallback(async () => {
    const c = await api.businessCheck(id);
    setCheck(c);
    setForm({legal_name: c.legal_name, tax_id: c.tax_id, licence_number: c.licence_number});
  }, [api, id]);
  useEffect(() => {
    void load().catch(e => setError({text: errorText(e)}));
  }, [load]);
  useEffect(() => onEvent(e => {
    if (e.event === 'business.checked') {
      void load();
    }
  }), [onEvent, load]);

  const back = (): void => navigation.goBack();
  if (!check) {
    return <Screen title="Green tick" onBack={back}>{error ? <Banner tone="danger" title={error.text} /> : <SkeletonList rows={3} />}</Screen>;
  }
  if (check.verified) {
    return (
      <Screen title="Green tick" onBack={back}>
        <EmptyState icon="shield" title={`${name} is checked`}
                    message="Customers see a green tick next to your name, and can pay on your phone when theirs is off." />
      </Screen>
    );
  }
  if (check.status === 'pending') {
    return (
      <Screen title="Green tick" onBack={back}>
        <EmptyState icon="clock" title="We're looking at your licence"
                    message={`Sent ${check.submitted_at ? relativeTime(check.submitted_at) : 'just now'}. It usually takes one working day, and you'll get a notification.`} />
      </Screen>
    );
  }
  const ready = form.legal_name.trim().length > 1 && form.tax_id.replace(/\D/g, '').length === 10 && form.licence_number.trim().length > 3 && doc;
  return (
    <Screen title="Green tick" subtitle={name} onBack={back} footer={(
      <Button title="Send for checking" disabled={!ready} loading={busy} onPress={async () => {
        setBusy(true);
        setError(null);
        try {
          setCheck(await api.submitBusinessCheck(id, {...form, document_base64: doc?.base64 ?? ''}));
        } catch (e) {
          setError({code: (e as {code?: string}).code, text: errorText(e)});
        } finally {
          setBusy(false);
        }
      }} />
    )}>
      {check.status === 'rejected' ? <Banner tone="warning" title="Not approved yet" message={check.reason ?? undefined} /> : null}
      <Text variant="callout" tone="muted" style={{marginBottom: 18}}>
        We compare your licence with the Ministry of Trade's register. Only our reviewers see the photo.
      </Text>
      <TextField label="Name on the licence" value={form.legal_name} autoCapitalize="words" maxLength={120}
                 onChangeText={v => setForm(f => ({...f, legal_name: v}))} />
      <TextField label="Tax number (TIN)" value={form.tax_id} placeholder="10 digits" keyboardType="number-pad" maxLength={14}
                 onChangeText={v => setForm(f => ({...f, tax_id: v}))} />
      <TextField label="Licence number" value={form.licence_number} autoCapitalize="characters" maxLength={60}
                 onChangeText={v => setForm(f => ({...f, licence_number: v}))} />
      <DocumentPhoto title="Photo of the licence" doc={doc} onChange={setDoc} onError={m => setError(m ? {text: m} : null)} />
      {error ? (
        <View style={{gap: 8}}>
          <Banner tone="danger" title={error.text} />
          {error.code === 'KYC_FIRST' ? <Button title="Verify my ID" kind="secondary" onPress={() => navigation.navigate('Verification')} /> : null}
        </View>
      ) : null}
    </Screen>
  );
}
