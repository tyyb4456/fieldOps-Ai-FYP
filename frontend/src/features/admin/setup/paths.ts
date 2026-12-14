const SETUP = '/admin/setup'

export const setupPath = {
  home: SETUP,
  skills: `${SETUP}/skills`,
  regions: `${SETUP}/regions`,
  assetTypes: `${SETUP}/asset-types`,
  technicians: `${SETUP}/technicians`,
  technician: (id: string) => `${SETUP}/technicians/${id}`,
  customers: `${SETUP}/customers`,
  customer: (id: string) => `${SETUP}/customers/${id}`,
  assets: `${SETUP}/assets`,
  invitations: `${SETUP}/invitations`,
  asset: (id: string) => `${SETUP}/assets/${id}`,
}
