import './src/lib/secureRandom'; // first: the crypto libraries need it while they load
import {AppRegistry} from 'react-native';
import App from './src/App';
import {name as appName} from './app.json';

AppRegistry.registerComponent(appName, () => App);
