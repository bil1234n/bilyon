import React, {useEffect, useState} from 'react';
import {View} from 'react-native';
import {config} from '../../config';
import type {Limits} from '../../api/client';
import {formatMinor} from '../../lib/money';
import type {MainScreenProps} from '../../navigation/types';
import {useApp} from '../../state/AppContext';
import {Banner, Card, Divider, ProgressBar, Row, Screen, Skeleton, Text} from '../../ui/components';
import {errorText} from '../errors';

export function LimitsScreen({navigation}: MainScreenProps<'Limits'>): React.JSX.Element {
  const {api} = useApp();
  const [l, setL] = useState<Limits | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.limits(config.defaultCurrency).then(setL).catch(e => setError(errorText(e)));
  }, [api]);
  const used = l ? l.daily_used / l.daily_limit : 0;
  return (
    <Screen title="Spending limits" onBack={() => navigation.goBack()}>
      {error ? <Banner tone="danger" title="Couldn't load limits" message={error} /> : null}
      <Card>
        <Text variant="overline" tone="faint">Last 24 hours</Text>
        {l ? (
          <>
            <Row style={{justifyContent: 'space-between', marginTop: 10, marginBottom: 10}}>
              <Text variant="title">{formatMinor(l.daily_used, config.defaultCurrency)}</Text>
              <Text variant="callout" tone="muted">of {formatMinor(l.daily_limit, config.defaultCurrency)}</Text>
            </Row>
            <ProgressBar value={used} tone={used > 0.9 ? 'danger' : used > 0.7 ? 'warning' : 'primary'} />
            <Text variant="caption" tone="muted" style={{marginTop: 8}}>
              {formatMinor(l.daily_remaining, config.defaultCurrency)} left. It frees up again bit by bit over 24 hours.
            </Text>
          </>
        ) : <View style={{gap: 10, marginTop: 10}}><Skeleton height={30} width="50%" /><Skeleton height={8} /></View>}
      </Card>
      {l ? (
        <Card style={{marginTop: 16}}>
          <Row style={{justifyContent: 'space-between', paddingVertical: 10}}>
            <Text variant="callout" tone="muted">Largest single payment</Text>
            <Text variant="callout">{formatMinor(l.single_max, config.defaultCurrency)}</Text>
          </Row>
          <Divider />
          <Row style={{justifyContent: 'space-between', paddingVertical: 10}}>
            <Text variant="callout" tone="muted">Payments this hour</Text>
            <Text variant="callout">{l.hourly_count} of {l.hourly_max}</Text>
          </Row>
        </Card>
      ) : null}
      <Text variant="caption" tone="faint" style={{marginTop: 14}}>
        Limits apply to money you send to other people. Moving money between your own currencies doesn't count.
      </Text>
    </Screen>
  );
}
