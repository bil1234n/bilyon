import React, {useCallback, useEffect, useState} from 'react';
import {View} from 'react-native';
import type {Device} from '../../api/client';
import {b64u} from '../../lib/bytes';
import {offlineAlias} from '../../offline/wallet';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {useAsk} from '../../ui/Ask';
import {Avatar, Banner, Button, Card, Divider, EmptyState, ListItem, Pill, Screen, SkeletonList, Text} from '../../ui/components';
import {useToast} from '../../ui/Toast';
import {errorText} from '../errors';

const TONE = {ACTIVE: 'success', FROZEN: 'danger', REVOKED: 'neutral'} as const;

export function DevicesScreen({navigation}: MainScreenProps<'Devices'>): React.JSX.Element {
  const toast = useToast();
  const ask = useAsk();
  const {api, hardware, session} = useApp();
  const [items, setItems] = useState<Device[] | null>(null);
  const [mine, setMine] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setItems((await api.devices()).items);
    } catch (e) {
      toast({tone: 'danger', title: 'Couldn\'t load your phones', message: errorText(e)});
    }
  }, [api, toast]);
  useEffect(() => {
    void load();
    if (session) {
      hardware.secureKeys.getOrCreateSigner(offlineAlias(session.user.id)).then(s => setMine(b64u(s.publicKey)))
        .catch(() => undefined);
    }
  }, [load, hardware, session]);

  async function remove(d: Device): Promise<void> {
    if (!await ask({title: `Remove ${d.name}?`, message: 'It won\'t be able to carry offline money any more.', yes: 'Remove', danger: true})) {
      return;
    }
    try {
      await api.revokeDevice(d.id);
      await load();
    } catch (e) {
      toast({tone: 'danger', title: 'Couldn\'t remove it', message: errorText(e)});
    }
  }

  const frozen = items?.some(d => d.status === 'FROZEN');
  return (
    <Screen title="Phones that pay offline" onBack={() => navigation.goBack()}>
      <Text variant="callout" tone="muted" style={{marginBottom: 14}}>
        Each phone signs offline payments with its own key. If you lose one, remove it here: it can't load any more
        money, and other phones refuse it.
      </Text>
      {frozen ? <Banner tone="danger" title="A phone was blocked"
                        message="It signed two different payments with the same money. Contact support." /> : null}
      {items?.length === 0 ? (
        <EmptyState icon="phone" title="No phone yet" message="Load money in Touch, and that phone shows up here." />
      ) : <Card padded={false} style={{paddingHorizontal: 16}}>
        {items === null ? <SkeletonList rows={2} /> : items.map((d, i) => (
          <View key={d.id}>
            {i ? <Divider inset={56} /> : null}
            <ListItem title={d.public_key === mine ? `${d.name} (this phone)` : d.name} subtitle={d.status === 'ACTIVE' ? 'Can carry offline money' : 'Can no longer pay offline'}
                      left={<Avatar name={d.name} icon="phone" />}
                      right={d.status === 'ACTIVE' && d.public_key !== mine ? (
                        <Button title="Remove" kind="danger" size="md" onPress={() => void remove(d)} />
                      ) : <Pill label={d.status.toLowerCase()} tone={TONE[d.status as keyof typeof TONE] ?? 'neutral'} />} />
          </View>
        ))}
      </Card>}
    </Screen>
  );
}
