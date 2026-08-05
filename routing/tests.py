from django.test import SimpleTestCase

from .services import RoutingService, RoutingServiceError


class ContinentClassificationTests(SimpleTestCase):
    def test_known_cities(self):
        cases = {
            'new_york': (40.71, -74.00, 'north_america'),
            'anchorage': (61.22, -149.90, 'north_america'),
            'sao_paulo': (-23.55, -46.63, 'south_america'),
            'paris': (48.85, 2.35, 'europe'),
            'tokyo': (35.69, 139.69, 'asia'),
            'sydney': (-33.87, 151.21, 'oceania'),
        }
        for name, (lat, lng, expected) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(RoutingService.classify_continent(lat, lng), expected)


class LandConnectionTests(SimpleTestCase):
    def test_cross_ocean_rejected(self):
        self.assertIsNotNone(RoutingService.land_connection_error(48.85, 2.35, 40.71, -74.00))
        self.assertIsNotNone(RoutingService.land_connection_error(35.69, 139.69, 40.71, -74.00))
        self.assertIsNotNone(RoutingService.land_connection_error(-33.87, 151.21, 40.71, -74.00))

    def test_north_south_america_darien_gap(self):
        error = RoutingService.land_connection_error(40.71, -74.00, -23.55, -46.63)
        self.assertIsNotNone(error)
        self.assertIn('Dari', error)
        error = RoutingService.land_connection_error(-23.55, -46.63, 40.71, -74.00)
        self.assertIsNotNone(error)
        self.assertIn('Dari', error)

    def test_same_continent_allowed(self):
        self.assertIsNone(RoutingService.land_connection_error(40.71, -74.00, 34.05, -118.24))
        self.assertIsNone(RoutingService.land_connection_error(48.85, 2.35, 41.01, 28.97))  # Paris->Istanbul
        self.assertIsNone(RoutingService.land_connection_error(-12.05, -77.04, 4.71, -74.07))  # Lima->Bogota


class RoutingServiceErrorTests(SimpleTestCase):
    def test_constructs_with_code_and_message(self):
        err = RoutingServiceError('NoRoute', 'Impossible route between points')
        self.assertEqual(err.osrm_code, 'NoRoute')
        self.assertEqual(err.osrm_message, 'Impossible route between points')
